import os
import unittest
from pathlib import Path
from unittest.mock import patch

from siteapp import load_app_environment


class LaunchEnvironment(unittest.TestCase):
    def test_render_secrets_precede_local_defaults(self):
        files = ["OPENAI_API_KEY=mounted\nSECRET_KEY=mounted", "OPENAI_API_KEY=local\nSECRET_KEY=local"]
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "SECRET_KEY": "dashboard"}, clear=True), \
                patch.object(Path, "read_text", autospec=True, side_effect=files) as read:
            load_app_environment(Path("/app"))
            self.assertEqual([call.args[0] for call in read.call_args_list],
                             [Path("/etc/secrets/.env"), Path("/app/.env")])
            self.assertEqual(os.environ["OPENAI_API_KEY"], "mounted")
            self.assertEqual(os.environ["SECRET_KEY"], "dashboard")

    def test_blank_email_settings_use_mounted_secrets(self):
        with patch.dict(os.environ, {"RESEND_API_KEY": "", "RESEND_FROM": " "}, clear=True), patch.object(
            Path, "read_text", side_effect=["RESEND_API_KEY=re_test\nRESEND_FROM=hello@example.org", FileNotFoundError()]
        ):
            load_app_environment(Path("/app"))
            self.assertEqual(os.environ["RESEND_API_KEY"], "re_test")
            self.assertEqual(os.environ["RESEND_FROM"], "hello@example.org")

    def test_local_launch_without_render(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(
            Path, "read_text", side_effect=[FileNotFoundError(), "SECRET_KEY=local"]
        ):
            load_app_environment(Path("/app"))
            self.assertEqual(os.environ["SECRET_KEY"], "local")
