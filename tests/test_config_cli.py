import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from icloud_for_agents import cli, config, sanitize
from icloud_for_agents.config import Config, ConfigError
from icloud_for_agents.drafts import Outbox
from icloud_for_agents.tools import Context


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.env"

    def tearDown(self):
        sanitize.clear_secrets()
        self.tmp.cleanup()

    def test_parse_env(self):
        values = config.parse_env_text(
            "# comment\nexport ICLOUD_USERNAME=me@icloud.com\nFROM_ADDRESSES = 'a@x.dev, b@x.dev'\n"
            "DEFAULT_TIMEZONE=Asia/Seoul # trailing\nbroken line\n")
        self.assertEqual(values, {"ICLOUD_USERNAME": "me@icloud.com",
                                  "FROM_ADDRESSES": "a@x.dev, b@x.dev",
                                  "DEFAULT_TIMEZONE": "Asia/Seoul"})

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_permissions_enforced(self):
        self.path.write_text("ICLOUD_USERNAME=me@icloud.com\n")
        os.chmod(self.path, 0o644)
        with self.assertRaises(ConfigError) as cm:
            config.load_config(self.path, environ={})
        self.assertIn("chmod 600", str(cm.exception))
        os.chmod(self.path, 0o600)
        cfg = config.load_config(self.path, environ={})
        self.assertEqual(cfg.username, "me@icloud.com")

    def test_env_overrides_file_and_lists(self):
        self.path.write_text("ICLOUD_USERNAME=file@icloud.com\nFROM_ADDRESSES=a@x.dev;b@x.dev\n")
        os.chmod(self.path, 0o600)
        cfg = config.load_config(self.path, environ={"ICLOUD_USERNAME": "env@icloud.com"})
        self.assertEqual(cfg.username, "env@icloud.com")
        self.assertEqual(cfg.from_addresses, ["a@x.dev", "b@x.dev"])
        self.assertTrue(cfg.is_allowed_from("A@X.dev"))
        self.assertFalse(cfg.is_allowed_from("env@icloud.com"))

    def test_default_allowlist_is_icloud_address(self):
        cfg = Config(username="me@icloud.com")
        self.assertEqual(cfg.allowed_from(), ["me@icloud.com"])

    def test_imap_login_candidates(self):
        self.assertEqual(Config(username="john.doe@icloud.com").imap_login_candidates(),
                         ["john.doe", "john.doe@icloud.com"])
        self.assertEqual(Config(username="me@custom.dev").imap_login_candidates(), ["me@custom.dev"])
        with self.assertRaises(ConfigError):
            Config().imap_login_candidates()

    def test_password_from_keychain_then_env(self):
        cfg = Config(username="me@icloud.com", app_password_env="env-pass-1234")

        def keychain(cmd):
            self.assertEqual(cmd[:2], ["security", "find-generic-password"])
            return subprocess.CompletedProcess(cmd, 0, stdout="kc-pass-5678\n", stderr="")

        def missing(cmd):
            return subprocess.CompletedProcess(cmd, 44, stdout="", stderr="not found")

        self.assertEqual(config.get_app_password(cfg, runner=keychain), "kc-pass-5678")
        self.assertEqual(config.get_app_password(cfg, runner=missing), "env-pass-1234")
        self.assertEqual(sanitize.scrub("kc-pass-5678 env-pass-1234"), "[REDACTED] [REDACTED]")
        with self.assertRaises(ConfigError) as cm:
            config.get_app_password(Config(username="me@icloud.com"), runner=missing)
        self.assertIn("account.apple.com", str(cm.exception))

    def test_public_summary_has_no_password(self):
        cfg = Config(username="me@icloud.com", app_password_env="topsecret-pw")
        self.assertNotIn("topsecret-pw", json.dumps(cfg.public_summary()))


class ApproveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(username="me@icloud.com", from_addresses=["hi@example.dev"])
        self.outbox = Outbox(Path(self.tmp.name) / "outbox")
        self.ctx = Context(config=self.cfg, password_provider=lambda c: "app-pass-0000",
                           outbox=self.outbox)
        self.draft = self.outbox.create(to=["bob@example.com"], subject="Hi", body="Hello",
                                        from_address="hi@example.dev", allowed_from=["hi@example.dev"])
        self.sent = []

    def tearDown(self):
        sanitize.clear_secrets()
        self.tmp.cleanup()

    def sender(self, cfg, password, msg, envelope_from, recipients):
        self.sent.append((cfg.smtp_login(), password, msg["From"], envelope_from, recipients))
        return msg["Message-ID"]

    def run_approve(self, answer="y", tty=True, before_answer=None):
        out = io.StringIO()

        def input_fn(prompt):
            if before_answer:
                before_answer()
            return answer

        code = cli.approve(self.ctx, self.draft.id, io.StringIO(), out, input_fn,
                           lambda s: tty, sender=self.sender)
        return code, out.getvalue()

    def test_no_id_picks_the_only_pending_draft(self):
        out = io.StringIO()
        code = cli.approve(self.ctx, None, io.StringIO(), out, lambda p: "y",
                           lambda s: True, sender=self.sender)
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(len(self.sent), 1)
        out = io.StringIO()
        code = cli.approve(self.ctx, None, io.StringIO(), out, lambda p: "y",
                           lambda s: True, sender=self.sender)
        self.assertEqual(code, 1)
        self.assertIn("No drafts are waiting", out.getvalue())

    def test_refuses_without_tty(self):
        code, out = self.run_approve(tty=False)
        self.assertEqual(code, 2)
        self.assertIn("interactive terminal", out)
        self.assertEqual(self.sent, [])

    def test_no_means_no(self):
        code, out = self.run_approve(answer="")
        self.assertEqual(code, 1)
        self.assertEqual(self.sent, [])
        self.assertIn("Subject:  Hi", out)

    def test_yes_sends_once_with_custom_from(self):
        code, out = self.run_approve(answer="y")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.sent, [("me@icloud.com", "app-pass-0000", "hi@example.dev",
                                      "hi@example.dev", ["bob@example.com"])])
        code, out = self.run_approve(answer="y")
        self.assertEqual(code, 1)
        self.assertIn("already sent", out)
        self.assertEqual(len(self.sent), 1)

    def test_change_between_show_and_send_is_caught(self):
        path = self.outbox.dir / ("%s.json" % self.draft.id)

        def tamper():
            data = json.loads(path.read_text())
            data["body"] = "Different"
            data["sha256"] = __import__("icloud_for_agents.drafts", fromlist=["x"]).content_hash(data)
            path.write_text(json.dumps(data))

        code, out = self.run_approve(answer="y", before_answer=tamper)
        self.assertEqual(code, 1)
        self.assertIn("changed since it was shown", out)
        self.assertEqual(self.sent, [])

    def test_from_removed_from_allowlist_is_refused(self):
        self.cfg.from_addresses = ["other@example.dev"]
        code, out = self.run_approve()
        self.assertEqual(code, 1)
        self.assertEqual(self.sent, [])


class CliJsonTest(unittest.TestCase):
    def test_tools_json(self):
        out = io.StringIO()
        code = cli.main(["tools", "--json"], ctx=Context(config=Config()), stdout=out)
        self.assertEqual(code, 0)
        doc = json.loads(out.getvalue())
        self.assertTrue(doc["ok"])
        self.assertGreaterEqual(len(doc["result"]["tools"]), 12)

    def test_notes_json_error(self):
        out = io.StringIO()
        code = cli.main(["notes", "--json"], ctx=Context(config=Config()), stdout=out)
        self.assertEqual(code, 1)
        doc = json.loads(out.getvalue())
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["error"]["code"], "not_available")

    def test_send_json_never_sends(self):
        with tempfile.TemporaryDirectory() as tmp:
            outbox = Outbox(Path(tmp))
            ctx = Context(config=Config(username="me@icloud.com"), outbox=outbox)
            out = io.StringIO()
            cli.main(["draft", "--to", "bob@example.com", "--subject", "s", "--body", "b", "--json"],
                     ctx=ctx, stdout=out)
            draft_id = json.loads(out.getvalue())["result"]["id"]
            out = io.StringIO()
            cli.main(["send", draft_id, "--json"], ctx=ctx, stdout=out)
            self.assertEqual(json.loads(out.getvalue())["result"]["status"], "approval_required")


if __name__ == "__main__":
    unittest.main()
