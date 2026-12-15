"""Exercise the generator with a temporary database and no external API calls."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event
from urllib.error import HTTPError
from unittest.mock import patch

from flask import Flask

import siteapp
from siteapp.ai import generate_text
from siteapp.db import get_db
from siteapp.routes_generator import STAGES


ANSWER = json.dumps({"complete_prompt": "Build a responsive portfolio with complete files.", "cards": [
    {"stage": STAGES[i], "suggestion": f"Suggestion {i}", "answer": f"Answer {i}", "title": f"Title {i}", "prompt": f"Write version {i}", "steps": [dict(action=f"Draft section {i}-{j}", example=f"Example {i}-{j}") for j in range(3)]}
    for i in range(5)
]})


class GeneratorLimits(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        def isolated_app(*args, **kwargs):
            kwargs["instance_path"] = directory.name
            return Flask(*args, **kwargs)

        with patch.object(siteapp, "Flask", isolated_app), patch.object(siteapp, "load_local_environment"), \
                patch.dict("os.environ", DATABASE_URL="", SECRET_KEY="test", OPENAI_API_KEY="test"):
            self.app = siteapp.create_app()
        self.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
        with self.app.app_context():
            db = get_db()
            db.execute("INSERT INTO users(username,password_hash) VALUES ('one','x'),('two','x')")
            db.commit()
        self.client = self.signed_in(1)
        model = patch("siteapp.routes_generator.generate_text", return_value=ANSWER)
        self.generate = model.start()
        self.addCleanup(model.stop)

    def signed_in(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session.update(user_id=user_id, session_version=0, csrf_token="test")
        return client

    def submit(self, client=None, **data):
        fields = dict(idea="Plan my week", csrf_token="test")
        fields.update(data)
        return (client or self.client).post("/prompt-generator", data=fields)

    def test_generator_navigation_and_login(self):
        guest = self.app.test_client()
        for path in ("/", "/feed", "/projects"):
            self.assertIn(b'href="/prompt-generator"', guest.get(path).data)
        response = guest.get("/prompt-generator")
        self.assertEqual(response.location, "/login?next=prompt_generator")
        self.assertIn(b"Sign in to continue", guest.get(response.location).data)
        with guest.session_transaction() as session:
            token = session["csrf_token"]
        with patch("siteapp.routes_auth.check_password_hash", return_value=True):
            login = guest.post(response.location, data=dict(
                username="one", password="example", csrf_token=token,
            ))
        self.assertEqual(login.location, "/prompt-generator")
        self.assertIn(b'id="generate"', guest.get(login.location).data)
        for path in ("/", "/account", "/saved-prompts"):
            self.assertIn(b'href="/prompt-generator"', guest.get(path).data)
        self.assertEqual(guest.get("/login?next=https://example.org").location, "/account")
        self.generate.assert_not_called()

    def test_three_sets_then_paywall_and_save(self):
        for left in (2, 1, 0):
            page = self.submit().get_data(as_text=True)
            self.assertIn(f"{left} of 3 AI-generated prompted tries left", page)
            self.assertEqual(page.count('class="variant"'), 5)
        self.assertIn("Explore Premium", page)
        self.assertIn('id="save"', page)
        self.assertNotIn('id="generate"', page)
        self.assertEqual(self.submit(self.signed_in(1)).status_code, 429)
        self.assertEqual(self.generate.call_count, 3)
        self.assertIn(b"0 left today", self.client.get("/subscription").data)
        saved = self.client.post("/prompt-generator/save", headers={"Accept": "application/json"},
                                 data=dict(csrf_token="test", folder_id="new", folder_name="Week",
                                           title="Plan", prompt_text="Draft a weekly plan"))
        self.assertIn("folder_id", saved.json)
        self.assertEqual(self.submit(self.signed_in(2)).status_code, 200)
        with self.app.app_context():
            get_db().execute("UPDATE basic_ai_tries SET started_at = started_at - 86400")
            get_db().commit()
        self.assertIn(b"2 of 3 AI-generated prompted tries left", self.submit().data)

    def test_missing_key_uses_templates_without_spending_a_try(self):
        self.app.config["OPENAI_API_KEY"] = ""
        with patch("siteapp.routes_generator.local_ai_supported", return_value=False):
            page = self.submit().get_data(as_text=True)
        self.assertIn("Template mode", page)
        self.assertIn("No try was used", page)
        self.generate.assert_not_called()

    def test_repeated_checklists_offer_five_templates_without_charging(self):
        payload = json.loads(ANSWER)
        for card in payload["cards"]:
            card["steps"] = payload["cards"][0]["steps"]
        self.generate.return_value = json.dumps(payload)
        page = self.submit(idea="Build a pottery class scheduler").text
        self.assertIn("No try was used", page)
        self.assertIn("3 of 3", page)
        self.assertEqual(page.count('class="pick"'), 5)
        self.assertIn("Build a pottery class scheduler", page)
        self.assertIn('id="destination"', page)
        instructions = self.generate.call_args.args[1]
        self.assertIn("in order", instructions)
        self.assertIn("runnable tests", instructions)
        self.assertIn("expected behavior", instructions)

    def test_invalid_provider_output_logs_no_prompt(self):
        self.generate.return_value = "private response"
        with self.assertLogs(self.app.logger, "WARNING") as logs:
            page = self.submit(idea="private idea")
        self.assertIn(b"No try was used", page.data)
        self.assertIn("five-card format", str(logs.output))
        self.assertNotIn("private", str(logs.output))

    def test_invalid_fallback_and_duplicate_requests(self):
        self.submit(idea=" ")
        self.generate.assert_not_called()
        self.generate.return_value = None
        self.assertIn(b"No try was used", self.submit().data)
        self.generate.return_value = ANSWER
        self.submit(generation_id="same")
        self.assertIn(b"already submitted", self.submit(generation_id="same").data)
        self.assertEqual(self.generate.call_count, 2)
        self.assertIn(b"2 of 3 AI-generated prompted tries left", self.client.get("/prompt-generator").data)

    def test_category_guides_generation_and_fallback(self):
        for category, focus in [("Coding", "file structure"), ("Writing", "polished copy"),
                                ("Design", "typography")]:
            page = self.submit(self.signed_in(2) if category == "Design" else self.client, category=category).text
            self.assertIn(f'value="{category}" selected', page)
            self.assertIn(focus, self.generate.call_args.args[1])
        self.generate.return_value = None
        self.assertIn("Define the outcome", self.submit(self.signed_in(2), category="Other").text)

    def test_unknown_category_rejected_before_generation(self):
        self.assertIn("Choose a listed category", self.submit(category="Unknown").text)
        self.generate.assert_not_called()

    def test_generator_uses_only_the_main_idea(self):
        self.assertNotIn(b'name="details"', self.client.get("/prompt-generator").data)
        self.submit(idea="Write a story", details="Old optional field")
        self.assertEqual(self.generate.call_args.args[2], "Write a story")

    def test_rejects_active_markup_before_generation(self):
        response = self.submit(idea="＜ＳＣＲＩＰＴ＞")
        self.assertIn(b"Use plain text", response.data)
        self.generate.assert_not_called()

    def test_rejects_profanity_in_brief_without_calling_model(self):
        response = self.submit(idea="Write a damn launch email")
        self.assertIn(b"Profanity isn&#39;t allowed", response.data)
        self.generate.assert_not_called()
        self.assertNotIn(b'class="variant"', response.data)

        response = self.submit(idea="Make it a shit joke")
        self.assertIn(b"Profanity isn&#39;t allowed", response.data)
        self.generate.assert_not_called()

    def test_rejects_profanity_in_generated_output(self):
        payload = json.loads(ANSWER)
        payload["cards"][0]["steps"][1]["action"] = "Use a shit joke"
        self.generate.return_value = json.dumps(payload)

        response = self.submit()

        self.assertIn(b"The generated prompts included language", response.data)
        self.assertNotIn(b'class="variant"', response.data)
        self.assertNotIn(b"shit", response.data.lower())

    def test_premium_and_cancellation(self):
        for _ in range(3):
            self.submit()
        for status in ("active", "trialing", "canceled"):
            with self.app.app_context():
                get_db().execute("UPDATE users SET subscription_plan='premium', subscription_status=?", (status,))
                get_db().commit()
            self.assertEqual(self.submit().status_code, 429 if status == "canceled" else 200)

    def test_concurrent_final_try(self):
        self.submit()
        self.submit()
        started, release = Event(), Event()

        def slow_generation(*args, **kwargs):
            started.set()
            release.wait(5)
            return ANSWER

        self.generate.side_effect = slow_generation
        other = self.signed_in(1)
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.submit, other)
            try:
                self.assertTrue(started.wait(3))
                self.assertIn(b"in progress", self.submit().data)
            finally:
                release.set()
            self.assertEqual(result.result().status_code, 200)
        self.assertEqual(self.generate.call_count, 3)
        self.assertEqual(self.submit().status_code, 429)

    @patch("siteapp.ai.urlopen")
    def test_provider_errors_preserve_tries_and_hide_secrets(self, send):
        self.generate.side_effect = generate_text
        for status, code, notice in [(401, "invalid_api_key", "access its AI model"),
                                     (429, "insufficient_quota", "usage limit"),
                                     (429, "rate_limit_exceeded", "busy")]:
            body = json.dumps({"error": {"code": code, "message": "private-value"}}).encode()
            send.side_effect = HTTPError("https://example.org", status, "error", {}, BytesIO(body))
            with self.assertLogs(self.app.logger, "WARNING") as logs:
                page = self.submit().text
            self.assertIn(notice, page)
            self.assertIn("No try was used", page)
            self.assertNotIn("private-value", page + str(logs.output))
        send.side_effect = TimeoutError()
        self.assertIn("took too long", self.submit().text)
        send.side_effect = None
        send.return_value.__enter__.return_value.read.return_value = json.dumps({
            "output": [{"type": "message", "content": [{"type": "output_text", "text": ANSWER}]}]
        }).encode()
        self.assertIn("Write version 0", self.submit().text)

    def test_coding_returns_selectable_prompt_cards_only(self):
        page = self.submit(idea="Make a 3D game", category="Coding").text
        self.assertEqual(page.count('class="pick"'), 5)
        self.assertEqual(page.count('class="copy"'), 5)
        self.assertIn('id="all"', page)
        self.assertNotIn('id="finished-work"', page)
        self.assertNotIn('id="revise"', page)
        instructions = self.generate.call_args.args[1]
        self.assertIn("complete runnable code", instructions)
        self.assertIn("usable on its own", instructions)
        self.assertEqual(self.generate.call_args.kwargs["output_format"]["schema"]["required"], ["complete_prompt", "cards"])

    def test_provider_failure_shows_selectable_game_cards(self):
        self.generate.return_value = None
        page = self.submit(category="Coding", idea="Build a 3D game").text
        self.assertEqual(page.count('class="variant"'), 5)
        self.assertEqual(page.count('class="pick"'), 5)
        self.assertIn("Build the 3D scene", page)
        self.assertIn("Package the playable game", page)
        self.assertIn("No try was used", page)
        self.assertIn("3 of 3", page)

    def test_cards_display_in_dependency_order(self):
        payload = json.loads(ANSWER)
        payload["cards"].reverse()
        self.generate.return_value = json.dumps(payload)
        page = self.submit().text
        positions = [page.index(f"Title {i}") for i in range(5)]
        self.assertEqual(positions, sorted(positions))
        for i, stage in enumerate(STAGES, 1):
            self.assertIn(f"Step {i} · {stage}", page)

    def test_answers_follow_their_cards_and_save_privately(self):
        payload = json.loads(ANSWER)
        payload["cards"].reverse()
        self.generate.return_value = json.dumps(payload)
        page = self.submit().text
        self.assertEqual(page.count('class="card-answer"'), 5)
        for i, fragment in enumerate(page.split('<article class="variant">')[1:]):
            self.assertIn(f'Title {i}', fragment)
            self.assertIn(f'Answer {i}</textarea>', fragment)
        saved = self.client.post("/prompt-generator/save", headers={"Accept": "application/json"},
                                 data=dict(csrf_token="test", folder_id="new", folder_name="Demo",
                                           title="Scene", prompt_text="Build the scene",
                                           step_result="<script>startScene()</script>"))
        self.assertIn("&lt;script&gt;startScene()", self.client.get(saved.json["assemble_url"]).text)
        with self.app.app_context():
            db = get_db()
            db.execute("UPDATE prompt_folders SET is_public=1")
            db.commit()
        self.assertNotIn("startScene", self.signed_in(2).get("/projects").text)

    def test_missing_answer_is_not_charged(self):
        payload = json.loads(ANSWER)
        del payload["cards"][2]["answer"]
        self.generate.return_value = json.dumps(payload)
        page = self.submit().text
        self.assertIn("without AI answers", page)
        self.assertIn("3 of 3", page)
        self.assertNotIn('class="card-answer"', page)

    def test_suggestions_in_chatgpt_prompt_and_not_answer(self):
        page = self.submit(idea="Build a timed puzzle game").text
        self.assertEqual(page.count('class="preview"'), 5)
        for i, fragment in enumerate(page.split('<article class="variant">')[1:]):
            prompt = fragment.split('class="editor"', 1)[1].split('</textarea>', 1)[0]
            self.assertIn(f"Suggestion {i}", fragment.split('class="editor"')[0])
            self.assertIn(f"Suggestion {i}", prompt)
            self.assertIn(f"Draft section {i}", prompt)
            self.assertNotIn(f"Answer {i}", prompt)
        self.assertIn("fresh ChatGPT conversation", self.generate.call_args.args[1])

    def test_repeated_suggestions_do_not_spend_a_try(self):
        payload = json.loads(ANSWER)
        for card in payload["cards"]:
            card["suggestion"] = "Make it better."
        self.generate.return_value = json.dumps(payload)
        page = self.submit().text
        self.assertIn("No try was used", page)
        self.assertNotIn("Make it better.", page)

    def test_website_prompt_is_one_deliverable_before_cards(self):
        page = self.submit(idea="Build my portfolio website", category="Coding").text
        self.assertLess(page.index('id="complete-prompt"'), page.index('class="variant"'))
        complete = page.split('id="complete-prompt"', 1)[1].split("</textarea>", 1)[0]
        self.assertIn("Build a responsive portfolio with complete files.", complete)
        for i in range(5):
            self.assertEqual(complete.count(f"Suggestion {i}"), 1)
        self.assertIn("runnable source files", self.generate.call_args.args[1])
        self.assertEqual(self.generate.call_count, 1)
        self.assertIn("2 of 3", page)

    def test_empty_complete_prompt_preserves_quota(self):
        self.generate.return_value = json.dumps(dict(json.loads(ANSWER), complete_prompt=" "))
        page = self.submit().text
        self.assertNotIn('id="complete-prompt"', page)
        self.assertIn("No try was used", page)

    def test_inline_suggestions_are_not_added_twice(self):
        payload = json.loads(ANSWER)
        payload["complete_prompt"] += " Suggestion 0"
        payload["cards"][0]["prompt"] += " Suggestion 0"
        self.generate.return_value = json.dumps(payload)
        page = self.submit().text
        for marker in ('id="complete-prompt"', 'class="editor"'):
            text = page.split(marker, 1)[1].split("</textarea>", 1)[0]
            self.assertEqual(text.count("Suggestion 0"), 1)

    def test_county_health_chart_templates(self):
        self.generate.return_value = None
        page = self.submit(idea="give me a prompt that gives me a chart that compare healthcare plans in allen county").text
        self.assertIn("allen county", page)
        self.assertIn("state and ZIP code", page)
        self.assertIn("monthly premium, deductible", page)
        self.assertIn("Not verified", page)
        self.assertIn('id="complete-prompt"', page)
        self.assertEqual(page.count('class="worked-steps"'), 5)
        self.assertNotIn("Identify the intended user", page)
        self.assertIn("3 of 3", page)
