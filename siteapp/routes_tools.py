"""Directory API for the AI tools hub."""

import re
from urllib.parse import urlsplit

from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for

from .db import get_db
from .tools_catalog import CATEGORIES, TOOLS


def tool_slug(tool):
    return re.sub(r"[^a-z0-9]+", "-", tool["name"].casefold()).strip("-")


def register_tools_routes(app):
    tools_by_slug = {tool_slug(tool): tool for tool in TOOLS}

    @app.route("/tools/request", methods=["GET", "POST"])
    def request_tool():
        if g.user is None:
            flash("Sign in to request an AI tool.", "error")
            return redirect(url_for("login"))

        database = get_db()
        plan = (g.user["subscription_plan"] or "free").casefold()
        has_paid_plan = (
            plan == "premium"
            and (g.user["subscription_status"] or "").casefold() in {"active", "trialing"}
        )
        request_count = database.execute(
            "SELECT COUNT(*) AS count FROM tool_requests WHERE user_id = ?",
            (g.user["id"],),
        ).fetchone()["count"]
        if not has_paid_plan and request_count >= 1:
            flash("Your one free tool suggestion has been used. A paid plan is required to send more.", "error")
            return redirect(url_for("subscription"))

        if request.method == "POST":
            name = request.form.get("name", "").strip()
            website = request.form.get("website", "").strip()
            category = request.form.get("category", "").strip()
            reason = request.form.get("reason", "").strip()
            try:
                parsed_website = urlsplit(website)
                valid_website = (
                    parsed_website.scheme == "https"
                    and bool(parsed_website.hostname)
                    and parsed_website.username is None
                    and parsed_website.password is None
                )
            except ValueError:
                valid_website = False

            if not 2 <= len(name) <= 100:
                flash("Tool names must be between 2 and 100 characters.", "error")
            elif len(website) > 2048 or not valid_website:
                flash("Enter a valid secure website address beginning with https://.", "error")
            elif category not in CATEGORIES[1:]:
                flash("Choose one of the listed tool categories.", "error")
            elif not 10 <= len(reason) <= 1000:
                flash("Tell us why this tool should be added (10–1,000 characters).", "error")
            else:
                database.execute("BEGIN IMMEDIATE")
                latest_count = database.execute(
                    "SELECT COUNT(*) AS count FROM tool_requests WHERE user_id = ?",
                    (g.user["id"],),
                ).fetchone()["count"]
                if not has_paid_plan and latest_count >= 1:
                    database.rollback()
                    flash("Your one free tool suggestion has been used. A paid plan is required to send more.", "error")
                    return redirect(url_for("subscription"))
                database.execute(
                    """INSERT INTO tool_requests (user_id, tool_name, website, category, reason)
                       VALUES (?, ?, ?, ?, ?)""",
                    (g.user["id"], name, website, category, reason),
                )
                database.commit()
                flash("Thanks—your tool suggestion has been sent for review.", "success")
                return redirect(url_for("account"))

        return render_template(
            "tool_request.html", categories=CATEGORIES[1:],
            request_count=request_count, has_paid_plan=has_paid_plan,
        )

    @app.get("/api/tools")
    def list_tools():
        query = request.args.get("q", "").strip().casefold()
        category = request.args.get("category", "All tools").strip()
        if category not in CATEGORIES:
            return jsonify(error="Choose a category from the available list."), 400

        tools = TOOLS
        if category != "All tools":
            tools = [tool for tool in tools if tool["category"] == category]
        if query:
            tools = [
                tool for tool in tools
                if query in " ".join(tool.values()).casefold()
            ]
        counts = {
            row["tool_slug"]: row["count"]
            for row in get_db().execute(
                "SELECT tool_slug, COUNT(*) AS count FROM tool_comments GROUP BY tool_slug"
            )
        }
        results = [
            {**tool, "slug": tool_slug(tool), "comment_count": counts.get(tool_slug(tool), 0)}
            for tool in tools
        ]
        return jsonify(results=results, categories=CATEGORIES)

    @app.route("/tools/<tool_slug_value>/comments", methods=["GET", "POST"])
    def tool_comments(tool_slug_value):
        tool = tools_by_slug.get(tool_slug_value)
        if tool is None:
            abort(404)

        if request.method == "POST":
            if g.user is None:
                flash("Sign in to post a comment.", "error")
                return redirect(url_for("login"))
            body = request.form.get("body", "").strip()
            parent_id_value = request.form.get("parent_id", "").strip()
            parent_id = None
            if parent_id_value:
                try:
                    parent_id = int(parent_id_value)
                except ValueError:
                    flash("That comment can’t be replied to.", "error")
                    return redirect(url_for("tool_comments", tool_slug_value=tool_slug_value))
                parent = get_db().execute(
                    "SELECT id, parent_id FROM tool_comments WHERE id = ? AND tool_slug = ?",
                    (parent_id, tool_slug_value),
                ).fetchone()
                if parent is None or parent["parent_id"] is not None:
                    flash("Replies can be added to a comment in this tool’s discussion.", "error")
                    return redirect(url_for("tool_comments", tool_slug_value=tool_slug_value))
            if not body or len(body) > 1000:
                flash("Comments and replies must be between 1 and 1,000 characters.", "error")
            else:
                database = get_db()
                has_premium = (
                    (g.user["subscription_plan"] or "").casefold() == "premium"
                    and (g.user["subscription_status"] or "").casefold() in {"active", "trialing"}
                )
                database.execute("BEGIN IMMEDIATE")
                if not has_premium:
                    daily_count = database.execute(
                        """SELECT COUNT(*) FROM tool_comments
                           WHERE user_id = ?
                             AND created_at >= datetime('now', 'start of day')
                             AND created_at < datetime('now', 'start of day', '+1 day')""",
                        (g.user["id"],),
                    ).fetchone()[0]
                    if daily_count >= 10:
                        database.rollback()
                        flash("You’ve reached the free limit of 10 comments today. Premium includes unlimited comments.", "error")
                        return redirect(url_for("subscription"))
                database.execute(
                    "INSERT INTO tool_comments (tool_slug, user_id, parent_id, body) "
                    "VALUES (?, ?, ?, ?)",
                    (tool_slug_value, g.user["id"], parent_id, body),
                )
                database.commit()
                flash("Your reply was posted." if parent_id else "Your comment was posted.", "success")
            return redirect(url_for("tool_comments", tool_slug_value=tool_slug_value))

        comments = get_db().execute(
            """SELECT tool_comments.id, tool_comments.parent_id,
                      tool_comments.body, tool_comments.created_at,
                      users.username AS author, users.avatar_id AS author_avatar,
                      users.is_demo AS author_is_demo,
                      users.subscription_plan,
                      users.subscription_status
               FROM tool_comments JOIN users ON users.id = tool_comments.user_id
               WHERE tool_comments.tool_slug = ?
            ORDER BY tool_comments.created_at DESC, tool_comments.id DESC""",
            (tool_slug_value,),
        ).fetchall()
        comment_tree = {row["id"]: {**dict(row), "replies": []} for row in comments}
        top_level_comments = []
        for comment in comment_tree.values():
            parent_id = comment["parent_id"]
            if parent_id in comment_tree:
                comment_tree[parent_id]["replies"].append(comment)
            else:
                top_level_comments.append(comment)
        daily_comment_count = 0
        has_premium = False
        if g.user is not None:
            has_premium = (
                (g.user["subscription_plan"] or "").casefold() == "premium"
                and (g.user["subscription_status"] or "").casefold() in {"active", "trialing"}
            )
            if not has_premium:
                daily_comment_count = get_db().execute(
                    """SELECT COUNT(*) FROM tool_comments
                       WHERE user_id = ?
                         AND created_at >= datetime('now', 'start of day')
                         AND created_at < datetime('now', 'start of day', '+1 day')""",
                    (g.user["id"],),
                ).fetchone()[0]
        return render_template(
            "tool_comments.html",
            tool=tool,
            comments=top_level_comments,
            tool_slug_value=tool_slug_value,
            daily_comment_count=daily_comment_count,
            has_premium=has_premium,
        )
