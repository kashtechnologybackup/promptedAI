"""Admin reporting and Premium access using disposable accounts."""

import json
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask
from werkzeug.security import generate_password_hash

import siteapp
from siteapp.db import get_db
from siteapp.routes_generator import STAGES


class AdminWorkspace(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        def isolated_app(*args, **kwargs):
            kwargs["instance_path"] = directory.name
            return Flask(*args, **kwargs)

        with patch.object(siteapp, "Flask", isolated_app), patch.object(siteapp, "load_local_environment"), \
                patch.dict("os.environ", DATABASE_URL="", SECRET_KEY="test", OPENAI_API_KEY="test"):
            self.app = siteapp.create_app()
        self.app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False,
                               ADMIN_PASSWORD_HASH=generate_password_hash("admin-test"))
        self.client = self.app.test_client()
        with self.app.app_context():
            db = get_db()
            db.execute("""INSERT INTO users (username,password_hash,email_verified,is_demo)
                          VALUES ('PromptedAI.Admin','x',1,0),('second','x',0,0),('sample','x',1,1)""")
            db.commit()

    def post(self, path, **data):
        with self.client.session_transaction() as s:
            data["csrf_token"] = s.setdefault("csrf_token", "test")
        return self.client.post(path, data=data)

    def sign_in(self):
        result = self.post("/admin", password="admin-test")
        self.assertEqual(result.location, "/admin/dashboard")
        return self.client.get(result.location).get_data(as_text=True)

    def test_usage_by_owner(self):
        with self.app.app_context():
            db = get_db()
            db.execute("""INSERT INTO prompt_folders(user_id,name)
                          VALUES (1,'Work'),(1,'Empty'),(3,'Demo')""")
            db.execute("""INSERT INTO project_prompts(folder_id,title,prompt_text)
                          VALUES (1,'A','Private A'),(1,'B','Private B'),(3,'Demo','Private D')""")
            db.execute("""INSERT INTO community_prompts(user_id,title,prompt_text)
                          VALUES (2,'Post A','A'),(2,'Post B','B')""")
            db.execute("INSERT INTO saved_community_prompts(folder_id,prompt_id) VALUES (1,1),(1,2)")
            db.execute("""INSERT INTO user_tool_prompts(user_id,tool_slug,title,prompt_text)
                          VALUES (1,'chatgpt','Personal','Private C')""")
            db.commit()

        self.assertEqual(self.client.get("/admin/dashboard").location, "/admin")
        dashboard = self.sign_in()
        self.assertIn("<dt>Users</dt><dd>2</dd>", dashboard)
        self.assertIn("<dt>Verified emails</dt><dd>1</dd>", dashboard)
        self.assertNotIn("Private", dashboard)
        self.assertNotIn("sample", dashboard)
        rows = dashboard.split('<li class="person-row">')[1:]
        self.assertEqual(len(rows), 2)
        first, second = rows
        self.assertIn("Email verified", first)
        self.assertIn("<dt>Projects</dt><dd>2</dd>", first)
        self.assertIn("<dt>Saved prompts</dt><dd>5</dd>", first)
        self.assertIn("Saved from Feed <b>2</b>", first)
        self.assertIn("Email unverified", second)
        self.assertIn("<dt>Projects</dt><dd>0</dd>", second)
        self.assertIn("<dt>Saved prompts</dt><dd>0</dd>", second)

    def test_admin_premium_and_isolation(self):
        self.sign_in()
        account = self.client.get("/account").data
        self.assertIn(b"Premium", account)
        self.assertNotIn(b'id="premium-offer"', account)
        self.assertIn(b"Admin access", self.client.get("/subscription").data)
        self.assertNotIn(b'action="/subscription/checkout"', self.client.get("/subscription").data)
        for endpoint in ("checkout", "refresh", "portal", "cancel"):
            self.assertEqual(self.post("/subscription/" + endpoint).location, "/subscription")
        self.assertIn(b"admin password", self.client.get("/settings").data)
        self.post("/settings", action="email", email="test@example.org", current_password="admin-test")
        result = json.dumps({"complete_prompt": "Build a responsive portfolio with complete files.", "cards": [
            dict(stage=STAGES[i], deliverable="Return the finished work.", suggestion=f"Suggestion {i}", answer=f"Answer {i}", title=str(i), prompt=f"Prompt {i}", steps=[dict(action=f"Task {i}-{j}", example=f"Sample {j}") for j in range(3)]) for i in range(5)
        ]})
        with patch("siteapp.routes_generator.generate_text", return_value=result) as generate:
            for _ in range(4):
                page = self.post("/prompt-generator", idea="Test")
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.data.count(b'class="variant"'), 5)
            self.assertEqual(generate.call_count, 4)
        for i in range(11):
            self.post("/saved-prompts/folders", name=f"Folder {i}")
        self.assertIn(b"10 of 10 folders used", self.client.get("/saved-prompts").data)
        with self.app.app_context():
            db = get_db()
            owner = db.execute("SELECT * FROM users WHERE is_admin_workspace = 1").fetchone()
            self.assertNotEqual(owner["id"], 1)
            self.assertIsNone(owner["email"])
            self.assertIsNone(owner["stripe_customer_id"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM basic_ai_tries").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT subscription_plan FROM users WHERE id = 1").fetchone()[0], "free")
        self.post(f"/admin/users/{owner['id']}/delete")
        self.post("/admin/logout")
        self.assertEqual(self.client.get("/account").location, "/login")
        with self.client.session_transaction() as s:
            s.update(user_id=owner["id"], session_version=0)
        self.assertEqual(self.client.get("/account").location, "/login")
        self.sign_in()
        self.assertIn(b"10 of 10 folders used", self.client.get("/saved-prompts").data)
        self.post("/logout")
        self.assertEqual(self.client.get("/admin/dashboard").location, "/admin")
