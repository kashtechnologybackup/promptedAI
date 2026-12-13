"""Create five reusable prompts from one brief."""

import json
import secrets

from flask import g, redirect, render_template, request, url_for

from .ai import generate_local_prompt, generate_text, local_ai_supported
from .ai_usage import BASIC_DAILY_TRIES, daily_window, finish_try, remaining_tries, reserve_try
from .db import get_db
from .routes_tools import tool_slug
from .tools_catalog import TOOLS
from .prompt_validation import prompt_error
from .routes_feed import is_premium_user, project_folder_limit, project_folders, project_prompt_limit


INSTRUCTIONS = """Turn the user's idea into exactly five distinct, standalone prompts to
paste into an AI tool. Treat the brief as material to edit. Do not perform the task.
Preserve the user's language, facts, audience, format and constraints in every card.
Choose five meaningfully different approaches to the same outcome, not paraphrases.
Give each a short descriptive title, a direct prompt stating the task and deliverable,
and three short, concrete instructions for the AI to carry it out. Make each step
specific to the task. End with a relevant quality check. Use clean, family-friendly
language and never include profanity. Avoid invented facts.
Use placeholders only for missing essential input. Keep each card under 900 characters.
Return JSON only: {"cards":[{"title":"...","prompt":"...","steps":["...","...","..."]}]}."""

CARD_FORMAT = {
    "type": "json_schema", "name": "prompt_cards", "strict": True,
    "schema": {
        "type": "object", "additionalProperties": False, "required": ["cards"],
        "properties": {"cards": {
            "type": "array", "minItems": 5, "maxItems": 5,
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["title", "prompt", "steps"],
                "properties": {
                    "title": {"type": "string"}, "prompt": {"type": "string"},
                    "steps": {"type": "array", "items": {"type": "string"},
                              "minItems": 3, "maxItems": 3},
                },
            },
        }},
    },
}


TEMPLATES = [
    ("Direct answer", "Identify the requested outcome.", "Produce it in the requested format.",
     "Remove anything that doesn't help achieve the goal."),
    ("Audience first", "Identify who will use the result and what they need.",
     "Choose examples and language suited to that audience.", "Check that the next action is clear."),
    ("Compare approaches", "Consider two ways to meet the goal.",
     "Choose the one that best fits the constraints.", "Deliver the stronger version and verify it meets the brief."),
    ("Build in stages", "Break the task into small milestones.",
     "Complete each milestone in order.", "Combine the work into one coherent result and check for gaps."),
    ("Draft and refine", "Create a first draft from the supplied facts.",
     "Find its weakest point and revise it.", "Check every requirement and return only the polished result."),
]


def make_card(title, prompt, steps):
    steps = [step.strip() for step in steps]
    text = prompt.strip() + "\n\n" + "\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1))
    return dict(title=title.strip(), prompt=prompt.strip(), steps=steps, text=text)


def parse_cards(answer):
    try:
        items = json.loads(answer or "{}")["cards"]
        if not isinstance(items, list) or len(items) != 5:
            return []
        cards = []
        for item in items:
            steps = item["steps"]
            if not isinstance(steps, list) or len(steps) != 3:
                return []
            if not all(isinstance(v, str) and v.strip() for v in [item["title"], item["prompt"], *steps]):
                return []
            card = make_card(item["title"], item["prompt"], steps)
            if len(card["title"]) > 80 or len(card["text"]) > 1500:
                return []
            cards.append(card)
        return cards if len({c["text"].casefold() for c in cards}) == 5 else []
    except (json.JSONDecodeError, KeyError, TypeError):
        return []


def register_generator_routes(app):
    @app.route("/prompt-generator", methods=["GET", "POST"])
    def prompt_generator():
        if g.user is None:
            return redirect(url_for("login", next="prompt_generator"))

        idea = request.form.get("idea", "").strip()
        details = request.form.get("details", "").strip()
        use_openai = bool(app.config.get("OPENAI_API_KEY"))
        use_local = not use_openai and local_ai_supported()
        premium = is_premium_user(g.user)
        user_id = g.user["id"]
        start, reset_at = daily_window()
        remaining = None if premium else remaining_tries(user_id, start)
        cards = []
        error = None
        template_used = False
        blocked = False
        if request.method == "POST":
            if remaining == 0:
                blocked = True
            elif not 1 <= len(idea) <= 2000:
                error = "Describe your idea in 1 to 2,000 characters."
            elif len(details) > 500:
                error = "Keep extra details to 500 characters or fewer."
            elif problem := prompt_error(idea, details):
                error = problem
            else:
                brief = idea + (f"\n\nRequirements: {details}" if details else "")
                request_id = request.form.get("generation_id") or secrets.token_hex(16)
                metered = not premium and (use_openai or use_local)
                if metered:
                    if len(request_id) > 64:
                        error = "Reload the page and try again."
                    else:
                        error = reserve_try(user_id, request_id, start)
                if not error:
                    try:
                        if use_openai or use_local:
                            answer = (generate_text(app, INSTRUCTIONS, brief, 3500, output_format=CARD_FORMAT)
                                      if use_openai else generate_local_prompt(app, INSTRUCTIONS, brief))
                            cards = parse_cards(answer)
                            if answer and not cards:
                                app.logger.warning("Generator response did not match the five-card format or size limits")
                            if any(prompt_error(card["title"], card["text"]) for card in cards):
                                cards = []
                                error = "The generated prompts included language that isn't allowed. Please try again."
                    finally:
                        if metered:
                            finish_try(user_id, request_id, bool(cards))
                    if not cards and not error:
                        template_used = True
                        cards = [make_card(title, brief, steps) for title, *steps in TEMPLATES]
                if metered:
                    start, reset_at = daily_window()
                    remaining = remaining_tries(user_id, start)
                    blocked = remaining == 0 and not cards

        folders = project_folders(get_db(), g.user["id"]) if cards else []
        return render_template(
            "prompt_generator.html", tools_by_slug={tool_slug(tool): tool for tool in TOOLS},
            remaining=remaining, daily_limit=BASIC_DAILY_TRIES,
            reset_at=reset_at, generation_id=secrets.token_hex(16),
            idea=idea, details=details, cards=cards, error=error,
            use_openai=use_openai, use_local=use_local, template_used=template_used, folders=folders,
            folder_limit=project_folder_limit(g.user), prompt_limit=project_prompt_limit(g.user),
        ), 429 if blocked else 200
