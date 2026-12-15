"""Verify guest previews and member access using only a temporary SQLite database."""

import re
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask
from werkzeug.security import generate_password_hash

import siteapp
from siteapp.db import get_db


class FeedVisibility(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        def isolated_app(*args, **kwargs):
            kwargs["instance_path"] = directory.name
            return Flask(*args, **kwargs)

        with patch.object(siteapp, "Flask", isolated_app), patch.object(siteapp, "load_local_environment"), \
                patch.dict("os.environ", DATABASE_URL="", SECRET_KEY="test"):
            app = siteapp.create_app()
        app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False)
        self.client = app.test_client()
        with app.app_context():
            db = get_db()
            db.execute("INSERT INTO users(username,password_hash) VALUES ('author','x'),('reader',?)",
                       (generate_password_hash("example"),))
            db.execute("INSERT INTO community_prompts(user_id,title,prompt_text) VALUES (1,'Hidden title','Hidden body')")
            db.execute("INSERT INTO community_prompt_ratings(prompt_id,user_id,rating) VALUES (1,2,5)")
            db.execute("INSERT INTO prompt_folders(user_id,name,is_public) VALUES (1,'Public project',1)")
            db.execute("INSERT INTO saved_community_prompts(folder_id,prompt_id) VALUES (1,1)")
            db.execute("INSERT INTO project_prompts(folder_id,title,prompt_text) VALUES (1,'Original','Public content')")
            db.commit()

    def test_feed_visibility(self):
        paths = ["/feed", "/feed?sort=top", "/", "/users/author", "/projects", "/users/author?tab=projects"]
        for path in paths:
            page = self.client.get(path).data
            self.assertIn(b'locked-feed-prompt', page, path)
            self.assertNotIn(b'Hidden title', page, path)
            self.assertNotIn(b'Hidden body', page, path)
            self.assertNotIn(b'feed-prompt-copy', page, path)
            if "projects" in path:
                self.assertIn(b'Public content', page, path)

        login = "/login?next=feed"
        self.client.get(login)
        with self.client.session_transaction() as session:
            token = session["csrf_token"]
        result = self.client.post(login, data=dict(username="reader", password="example", csrf_token=token))
        self.assertEqual(result.location, "/feed")
        for path in paths:
            page = self.client.get(path).data
            self.assertIn(b'Hidden body', page, path)
            self.assertNotIn(b'locked-feed-prompt', page, path)
        self.assertIn(b'feed-prompt-copy', self.client.get("/feed").data)

    def test_saved_projects_group_and_copy_prompts(self):
        with self.client.application.app_context():
            db = get_db()
            db.execute("INSERT INTO prompt_folders(user_id,name,sort_order) VALUES (1,'Second',2),(2,'Other',3)")
            db.execute("""INSERT INTO project_prompts(folder_id,title,prompt_text)
                          VALUES (2,'Another','Second body'),(3,'Private','Other account body')""")
            db.commit()
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0, csrf_token="test")
        page = self.client.get("/saved-prompts").get_data(as_text=True)
        first, second = page.split('id="project-2">Second')
        self.assertIn('id="project-1">Public project', first)
        self.assertIn("Public content", first)
        self.assertIn("Hidden body", first)
        self.assertIn("Second body", second)
        self.assertNotIn("Other account body", page)
        self.assertEqual(page.count('class="project-copy"'), 3)
        self.assertIn("folder=2#prompt-editor", page)
        idle = self.client.get("/saved-prompts?folder=1").data
        self.assertIn(b'<h1 class="admin-title" id="project-1">Public project</h1>', idle)
        self.assertIn(b'All saved projects', idle)
        self.assertNotIn(b'create-prompt-folder', idle)
        self.assertNotIn(b'prompt-folder-tabs', idle)
        self.assertNotIn(b'class="project-prompt-editor"', idle)
        self.assertIn(b'<details class="library-toggle">', idle)
        self.assertIn(b'<summary>Project settings</summary>', idle)
        add = self.client.get("/saved-prompts?add_prompt=1&folder=1").data
        self.assertIn(b'class="project-prompt-editor"', add)
        self.assertNotIn(b'name="project_prompt_id"', add)
        edit = self.client.get("/saved-prompts?folder=1&edit_project_prompt=1").data
        self.assertIn(b'name="project_prompt_id" value="1"', edit)
        self.assertNotIn(b"Second body", edit)
        result = self.client.post("/saved-prompts/folders/1/prompts", data={
            "title": "New", "prompt_text": "New body", "csrf_token": "test"
        }, follow_redirects=True)
        self.assertIn(b"New body", result.data)

    def test_edit_saved_feed_prompt_preserves_post_and_project_slot(self):
        with self.client.application.app_context():
            db = get_db()
            db.execute("UPDATE saved_community_prompts SET sort_order = 5")
            db.commit()
        path = "/saved-prompts/folders/1/prompts"
        data = dict(csrf_token="test", saved_feed_id="1", title="Edited", prompt_text="Edited body")
        with self.client.session_transaction() as session:
            session.update(user_id=2, session_version=0, csrf_token="test")
        self.client.post(path, data=data)
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0, csrf_token="test")
        editor = self.client.get("/saved-prompts?folder=1&edit_project_prompt=1&kind=feed").data
        self.assertIn(b'name="saved_feed_id" value="1"', editor)
        self.assertIn(b'Hidden body</textarea>', editor)
        self.assertNotIn(b'name="project_prompt_id"', editor)
        page = self.client.post(path, data=data, follow_redirects=True).data
        self.assertIn(b"Edited body", page)
        self.assertNotIn(b"Hidden body", page)
        self.client.post(path, data=data)
        with self.client.application.app_context():
            db = get_db()
            self.assertEqual(db.execute("SELECT prompt_text FROM community_prompts WHERE id=1").fetchone()[0], "Hidden body")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM project_prompts").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT sort_order FROM project_prompts WHERE title='Edited'").fetchone()[0], 5)
        page = self.client.post(path, data=dict(csrf_token="test", project_prompt_id="1",
                               title="Updated", prompt_text="Updated original"), follow_redirects=True).data
        self.assertIn(b"Updated original", page)
        self.assertIn(b"Edited body", page)

    def test_prompt_rules_apply_to_direct_submissions(self):
        with self.client.application.app_context():
            db = get_db()
            db.execute("UPDATE users SET password_hash = ? WHERE id = 1", (generate_password_hash("example"),))
            db.commit()
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0, csrf_token="test")
        project = "/saved-prompts/folders/1/prompts"
        for path, fields in [
            ("/feed", dict(prompt_text="D.a.m.n")),
            ("/planner", dict(action="save_prompt", prompt_title="damn", prompt_text="Draft")),
            ("/settings", dict(action="profile", current_password="example", prompt1_title="Example", prompt1_text="sh1t")),
            (project, dict(title="Bad", prompt_text="d\u200bamn", project_prompt_id="1")),
            (project, dict(title="damn", prompt_text="Text", saved_feed_id="1")),
        ]:
            with self.subTest(path=path):
                response = self.client.post(path, data=dict(csrf_token="test", **fields), follow_redirects=True)
                self.assertIn(b"Profanity", response.data)
        response = self.client.post("/prompt-generator/save", headers={"Accept": "application/json"},
                                    data=dict(csrf_token="test", folder_id=1, title="Test",
                                              prompt_text="&lt;script&gt;"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("plain text", response.json["error"])
        with self.client.application.app_context():
            db = get_db()
            self.assertEqual(db.execute("SELECT prompt_text FROM project_prompts").fetchone()[0], "Public content")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM saved_community_prompts").fetchone()[0], 1)
        result = self.client.post(project, data=dict(csrf_token="test", title="Class assignment",
                                  prompt_text="Explain why 2 < 3 & 4 > 1 in O'Brien's class."), follow_redirects=True)
        self.assertIn(b"2 &lt; 3 &amp; 4 &gt; 1", result.data)

    def test_feed_profanity_does_not_use_daily_post(self):
        with self.client.session_transaction() as session:
            session.update(user_id=2, session_version=0, csrf_token="test")

        def post(text):
            return self.client.post("/feed", data={
                "csrf_token": "test", "category": "Writing", "prompt_text": text
            }, follow_redirects=True)

        for word in ("damn", "FUCK", "s.h.i.t", "sh1t", "d\u200bamn", "ｆｕｃｋ"):
            with self.subTest(word=word):
                response = post(f"Write a {word} joke.")
                self.assertIn(b"Profanity isn&#39;t allowed", response.data)
                with self.client.application.app_context():
                    self.assertEqual(get_db().execute(
                        "SELECT COUNT(*) FROM community_prompts WHERE user_id = 2"
                    ).fetchone()[0], 0)

        clean = "Write a class assignment about classic literature."
        self.assertIn(b"Your prompt is live", post(clean).data)
        with self.client.application.app_context():
            rows = get_db().execute("SELECT prompt_text FROM community_prompts WHERE user_id = 2")
            self.assertEqual([row[0] for row in rows], [clean])

    def test_public_privacy_and_data_pages(self):
        app = self.client.application
        app.config.update(PRIVACY_CONTACT_EMAIL="", ADMIN_NOTIFICATION_EMAIL="private@example.org")
        for path in ("/", "/register", "/login", "/privacy", "/data-usage", "/your-data"):
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'href="/privacy"', page.data)
            self.assertIn(b'href="/data-usage"', page.data)
            if path == "/data-usage":
                self.assertIn(b'<h1 class="admin-title">Data Usage Policy</h1>', page.data)
                self.assertIn(b"When you generate prompts", page.data)
            self.assertIn(b'href="/your-data"', page.data)
            self.assertNotIn(b"private@example.org", page.data)
        app.config["PRIVACY_CONTACT_EMAIL"] = "privacy@example.org"
        for path in ("/privacy", "/data-usage", "/your-data"):
            self.assertIn(b"mailto:privacy@example.org", self.client.get(path).data)

    def test_project_guide(self):
        page = self.client.get("/project-guide")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.data.count(b'class="project-copy-text"'), 4)
        self.assertEqual(page.data.count(b'class="button project-copy"'), 4)
        self.assertIn(b'href="/project-guide"', self.client.get("/").data)
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0, csrf_token="test")
        self.assertIn(b'href="/project-guide"', self.client.get("/saved-prompts").data)

    def test_project_sharing_is_owner_only_and_reversible(self):
        url = "/saved-prompts/folders/1/share"
        with self.client.application.app_context():
            db = get_db()
            db.execute("UPDATE prompt_folders SET is_public=0, name='Weekend bag' WHERE id=1")
            db.commit()
        guest = self.client.application.test_client()
        share = {"csrf_token": "test", "action": "share"}
        with self.client.session_transaction() as session:
            session.update(user_id=2, session_version=0, csrf_token="test")
        self.client.post(url, data=share)
        self.assertNotIn(b'id="shared-1"', guest.get("/feed").data)
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0, csrf_token="test")
        self.assertIn(b"Share on Feed", self.client.get("/saved-prompts").data)
        self.assertEqual(self.client.post(url, data={"action":"share"}).status_code, 400)
        self.assertEqual(self.client.post(url, data=share).location, "/feed#shared-1")
        self.assertIn(b'href="/projects#project-1"', guest.get("/feed").data)
        self.assertIn(b'id="project-1"', guest.get("/projects").data)
        self.assertIn(b"Make private", self.client.get("/saved-prompts?folder=1").data)
        self.client.post(url, data={"csrf_token":"test", "action":"private"})
        for path in ("/feed", "/projects", "/users/author?tab=projects"):
            self.assertNotIn(b"Weekend bag", guest.get(path).data)
        self.assertIn(b"Public content", self.client.get("/saved-prompts").data)

    def test_project_export_access_and_order(self):
        url = "/saved-prompts/folders/1/export?download=txt"
        self.assertEqual(self.client.get(url).status_code, 302)
        with self.client.session_transaction() as session:
            session.update(user_id=2, session_version=0)
        self.assertEqual(self.client.get(url).status_code, 404)
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0)
        with self.client.application.app_context():
            db = get_db()
            db.execute("UPDATE saved_community_prompts SET sort_order = 2")
            db.execute("UPDATE project_prompts SET sort_order = 1")
            db.commit()
        response = self.client.get(url)
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertLess(response.data.index(b"Public content"), response.data.index(b"Hidden body"))
        self.assertIn(b"2. Hidden title (Feed: author)", response.data)

    @patch("siteapp.routes_generator.generate_text")
    def test_project_generation(self, generate):
        url = "/saved-prompts/folders/1/export"
        self.client.application.config.update(OPENAI_API_KEY="test")
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0, csrf_token="test")
        page = self.client.get(url).get_data(as_text=True)
        data = dict(re.findall(r'name="(digest|generation_id|csrf_token)" value="([^"]+)"', page))
        self.assertIn(b"project changed", self.client.post(url, data=dict(data, digest="old")).data)
        generate.assert_not_called()
        generate.return_value = None
        failed = self.client.post(url, data=data)
        self.assertIn(b"3 remaining", failed.data)
        data["generation_id"] = "retry"
        generate.return_value = "<script>example()</script>"
        data.update(kind="app", goal="Studio booking", audience="Students", details="Calendar view")
        response = self.client.post(url, data=data)
        self.assertEqual(response.status_code, 303)
        result_url = response.location
        result = self.client.get(result_url)
        self.assertIn(b"&lt;script&gt;example()", result.data)
        for choice in ("Website or app code", "Students", "Calendar view", "Studio booking"):
            self.assertIn(choice, generate.call_args.args[2])
        self.assertEqual(self.client.get(result_url + "?download=txt").text, generate.return_value)
        folder = self.client.get("/saved-prompts?folder=1")
        self.assertIn(b"Studio booking", folder.data)
        self.assertIn(result_url.encode(), folder.data)
        self.assertNotIn(b"Studio booking", self.client.get(url + "?download=txt").data)
        self.assertNotIn(b"Studio booking", self.client.get("/projects").data)
        self.assertIn(b"Hidden body", generate.call_args.args[2].encode())
        self.client.post(url, data=data)
        self.assertEqual(generate.call_count, 2)
        self.assertIn(b"2 remaining", self.client.get(url).data)
        with self.client.session_transaction() as session:
            session.update(user_id=2, session_version=0, csrf_token="test")
        self.assertEqual(self.client.get(result_url).status_code, 404)
        self.assertEqual(self.client.get(result_url + "?download=txt").status_code, 404)
        delete = dict(action="delete", csrf_token="test")
        self.assertEqual(self.client.post(result_url, data=delete).status_code, 404)
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0, csrf_token="test")
        self.assertEqual(self.client.post(result_url, data=delete).status_code, 302)
        self.assertEqual(self.client.get(result_url).status_code, 404)
        self.assertIn(b"Public content", self.client.get(url).data)

    @patch("siteapp.routes_generator.generate_text")
    def test_result_versions_and_invalid_choices(self, generate):
        url = "/saved-prompts/folders/1/export"
        self.client.application.config.update(OPENAI_API_KEY="test")
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0, csrf_token="test")

        def form():
            page = self.client.get(url).text
            return dict(re.findall(r'name="(digest|generation_id|csrf_token)" value="([^"]+)"', page))

        self.assertIn("Choose a result type", self.client.post(url, data=dict(form(), kind="bad")).text)
        invalid = dict(form(), details="<script>bad</script>")
        self.assertIn("Use plain text", self.client.post(url, data=invalid).text)
        generate.assert_not_called()
        self.assertIn("3 remaining", self.client.get(url).text)
        generate.side_effect = ["First version", "Second version"]
        first = self.client.post(url, data=dict(form(), kind="plan")).location
        second = self.client.post(url, data=dict(form(), kind="document")).location
        self.assertNotEqual(first, second)
        folder = self.client.get("/saved-prompts?folder=1").text
        self.assertIn(first, folder)
        self.assertIn(second, folder)
        self.assertIn("First version", self.client.get(first).text)
        self.assertIn("Second version", self.client.get(second).text)
        with self.client.application.app_context():
            db = get_db()
            db.execute("DELETE FROM prompt_folders WHERE id = 1")
            db.commit()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM project_results").fetchone()[0], 0)

    def test_private_assembly_with_feed_and_owner_steps(self):
        url = "/saved-prompts/folders/1/assemble"
        with self.client.session_transaction() as session:
            session.update(user_id=1, session_version=0, csrf_token="test")
        with self.client.application.app_context():
            db = get_db()
            db.execute("UPDATE project_prompts SET step_result = ?", ("<script>sample()</script>",))
            db.commit()
        page = self.client.get(url).text
        self.assertNotIn('name="generate"', page)
        self.assertNotIn('class="step-result"', page)
        self.assertIn('id="assembled"', page)
        self.assertLess(page.index("Hidden title"), page.index("Original"))
        data = dict(csrf_token="test", action="save", prompt_feed_1="Private feed copy",
                    prompt_owner_1="Private project copy",
                    assembled="First result and second",
                    digest=re.search(r'name="digest" value="([^"]+)"', page)[1])
        invalid = self.client.post(url, data=dict(data, prompt_owner_1=""))
        self.assertIn("Step 2", invalid.text)
        self.assertNotIn("Private feed copy", self.client.get(url).text)
        saved = self.client.post(url, data=data, follow_redirects=True)
        self.assertIn("Private feed copy", saved.text)
        self.assertIn("&lt;script&gt;sample()", saved.text)
        self.assertIn("First result and second", saved.text)
        self.assertEqual(self.client.post(url, data=data).status_code, 409)
        data.update(action="finish", digest=re.search(r'name="digest" value="([^"]+)"', saved.text)[1])
        final = self.client.post(url, data=data)
        self.assertEqual(final.status_code, 303)
        self.assertIn("First result and second", self.client.get(final.location).text)
        for path in ["/projects", "/feed", "/saved-prompts/folders/1/export"]:
            page = self.client.get(path).text
            self.assertNotIn("Private project copy", page)
            self.assertNotIn("First result", page)
        with self.client.session_transaction() as session:
            session.update(user_id=2, session_version=0, csrf_token="test")
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, data=data).status_code, 404)
        self.assertEqual(self.client.get(final.location).status_code, 404)
