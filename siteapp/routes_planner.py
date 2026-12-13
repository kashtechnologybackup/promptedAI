"""Private per-tool notes planner for signed-in users."""

import re

from flask import flash, g, redirect, render_template, request, url_for

from .db import get_db
from .prompt_validation import prompt_error
from .tools_catalog import TOOLS


def register_planner_routes(app):
    tool_by_slug = {
        re.sub(r"[^a-z0-9]+", "-", tool["name"].casefold()).strip("-"): tool
        for tool in TOOLS
    }

    @app.route("/planner", methods=["GET", "POST"])
    def planner():
        if g.user is None:
            flash("Sign in to use your planner.", "error")
            return redirect(url_for("login"))
        database = get_db()
        if request.method == "POST":
            action = request.form.get("action", "save")
            note_id = request.form.get("note_id", "").strip()
            prompt_id = request.form.get("prompt_id", "").strip()
            if action in {"save_prompt", "delete_prompt"}:
                if action == "delete_prompt":
                    if not prompt_id.isdigit():
                        flash("That saved prompt could not be found.", "error")
                    else:
                        deleted = database.execute(
                            "DELETE FROM user_tool_prompts WHERE id = ? AND user_id = ?",
                            (int(prompt_id), g.user["id"]),
                        ).rowcount
                        database.commit()
                        flash("Saved prompt deleted." if deleted else "That saved prompt could not be found.", "success" if deleted else "error")
                    return redirect(url_for("planner", tab="prompts"))

                prompt_title = request.form.get("prompt_title", "").strip()
                prompt_text = request.form.get("prompt_text", "").strip()
                prompt_tool_slug = request.form.get("prompt_tool_slug", "").strip()
                if not 1 <= len(prompt_title) <= 120:
                    flash("Prompt titles must be between 1 and 120 characters.", "error")
                elif not 1 <= len(prompt_text) <= 5000:
                    flash("Prompts must be between 1 and 5,000 characters.", "error")
                elif problem := prompt_error(prompt_title, prompt_text):
                    flash(problem, "error")
                elif prompt_tool_slug not in tool_by_slug:
                    flash("Choose an AI tool from the list.", "error")
                elif prompt_id and not prompt_id.isdigit():
                    flash("That saved prompt could not be found.", "error")
                elif prompt_id:
                    updated = database.execute(
                        """UPDATE user_tool_prompts SET tool_slug = ?, title = ?, prompt_text = ?,
                                  updated_at = CURRENT_TIMESTAMP
                           WHERE id = ? AND user_id = ?""",
                        (prompt_tool_slug, prompt_title, prompt_text, int(prompt_id), g.user["id"]),
                    ).rowcount
                    database.commit()
                    flash("Saved prompt updated." if updated else "That saved prompt could not be found.", "success" if updated else "error")
                else:
                    database.execute(
                        "INSERT INTO user_tool_prompts (user_id, tool_slug, title, prompt_text) "
                        "VALUES (?, ?, ?, ?)",
                        (g.user["id"], prompt_tool_slug, prompt_title, prompt_text),
                    )
                    database.commit()
                    flash("Prompt saved to your planner.", "success")
                return redirect(url_for("planner", tab="prompts"))

            if action == "delete":
                if not note_id.isdigit():
                    flash("That note could not be found.", "error")
                else:
                    deleted = database.execute(
                        "DELETE FROM user_tool_notes WHERE id = ? AND user_id = ?",
                        (int(note_id), g.user["id"]),
                    ).rowcount
                    database.commit()
                    flash("Note deleted." if deleted else "That note could not be found.", "success" if deleted else "error")
                return redirect(url_for("planner"))

            title = request.form.get("title", "").strip()
            body = request.form.get("body", "").strip()
            tool_slug = request.form.get("tool_slug", "").strip()
            if not 1 <= len(title) <= 120:
                flash("Note titles must be between 1 and 120 characters.", "error")
            elif not 1 <= len(body) <= 10000:
                flash("Notes must be between 1 and 10,000 characters.", "error")
            elif tool_slug not in tool_by_slug:
                flash("Choose an AI tool from the list.", "error")
            elif note_id and not note_id.isdigit():
                flash("That note could not be found.", "error")
            elif note_id:
                updated = database.execute(
                    """UPDATE user_tool_notes SET tool_slug = ?, title = ?, body = ?,
                              updated_at = CURRENT_TIMESTAMP
                       WHERE id = ? AND user_id = ?""",
                    (tool_slug, title, body, int(note_id), g.user["id"]),
                ).rowcount
                database.commit()
                flash("Note updated." if updated else "That note could not be found.", "success" if updated else "error")
            else:
                database.execute(
                    "INSERT INTO user_tool_notes (user_id, tool_slug, title, body) VALUES (?, ?, ?, ?)",
                    (g.user["id"], tool_slug, title, body),
                )
                database.commit()
                flash("Your private tool note was saved.", "success")
            return redirect(url_for("planner"))

        editing = None
        edit_id = request.args.get("edit", "")
        if edit_id.isdigit():
            editing = database.execute(
                "SELECT * FROM user_tool_notes WHERE id = ? AND user_id = ?",
                (int(edit_id), g.user["id"]),
            ).fetchone()

        editing_prompt = None
        edit_prompt_id = request.args.get("edit_prompt", "")
        if edit_prompt_id.isdigit():
            editing_prompt = database.execute(
                "SELECT * FROM user_tool_prompts WHERE id = ? AND user_id = ?",
                (int(edit_prompt_id), g.user["id"]),
            ).fetchone()

        rows = database.execute(
            "SELECT * FROM user_tool_notes WHERE user_id = ? ORDER BY tool_slug, updated_at DESC, id DESC",
            (g.user["id"],),
        ).fetchall()
        grouped = {}
        for row in rows:
            slug = row["tool_slug"]
            if slug not in tool_by_slug:
                continue
            grouped.setdefault(slug, {"tool": tool_by_slug[slug], "notes": []})["notes"].append(row)
        prompt_rows = database.execute(
            "SELECT * FROM user_tool_prompts WHERE user_id = ? ORDER BY tool_slug, updated_at DESC, id DESC",
            (g.user["id"],),
        ).fetchall()
        prompt_groups = {}
        for row in prompt_rows:
            slug = row["tool_slug"]
            if slug not in tool_by_slug:
                continue
            prompt_groups.setdefault(slug, {"tool": tool_by_slug[slug], "prompts": []})["prompts"].append(row)
        tool_options = [
            {**tool, "slug": slug} for slug, tool in tool_by_slug.items()
        ]
        return render_template(
            "planner.html", tools=tool_options, editing=editing,
            editing_prompt=editing_prompt,
            active_tab="prompts" if request.args.get("tab") == "prompts" else "notes",
            note_groups=list(grouped.values()),
            note_count=sum(len(group["notes"]) for group in grouped.values()),
            prompt_groups=list(prompt_groups.values()),
            prompt_count=sum(len(group["prompts"]) for group in prompt_groups.values()),
        )
