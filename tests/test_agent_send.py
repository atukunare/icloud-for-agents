import tempfile
import unittest
from pathlib import Path

from icloud_for_agents.audit import AuditLog
from icloud_for_agents.config import Config, load_config
from icloud_for_agents.drafts import Outbox
from icloud_for_agents.server import INSTRUCTIONS_AGENT_SEND, Server
from icloud_for_agents.tools import Context, ToolError, call_tool


class AgentSendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.sent = []

        def sender(cfg, password, msg, envelope_from, recipients):
            self.sent.append((msg, envelope_from, recipients))
            return "<sent-%d@example.dev>" % len(self.sent)

        self.cfg = Config(username="me@icloud.com", from_addresses=["hi@example.dev"],
                          default_timezone="UTC", allow_agent_send=True)
        self.ctx = Context(config=self.cfg, password_provider=lambda c: "pw", sender=sender,
                           outbox=Outbox(self.home / "outbox"))

    def tearDown(self):
        self.tmp.cleanup()
        from icloud_for_agents import sanitize
        sanitize.clear_secrets()

    def draft(self, to="bob@example.com", cc=None):
        args = {"to": to, "subject": "Hi", "body": "Hello Bob"}
        if cc:
            args["cc"] = cc
        return call_tool(self.ctx, "mail_draft_create", args)["result"]

    def audit(self):
        return AuditLog(self.home / "audit.jsonl").read()

    def test_disabled_never_sends(self):
        self.cfg.allow_agent_send = False
        d = self.draft()
        out = call_tool(self.ctx, "mail_send", {"draft_id": d["id"], "sha256": d["sha256"]})["result"]
        self.assertFalse(out["sent"])
        self.assertEqual(out["status"], "approval_required")
        self.assertEqual(self.sent, [])
        self.assertNotIn("mail_send", d["next_step"])

    def test_sends_with_matching_hash_and_audits(self):
        d = self.draft()
        self.assertIn("sha256=%s" % d["sha256"], d["next_step"])
        out = call_tool(self.ctx, "mail_send", {"draft_id": d["id"], "sha256": d["sha256"]})["result"]
        self.assertTrue(out["sent"])
        self.assertEqual(len(self.sent), 1)
        msg, env_from, rcpts = self.sent[0]
        self.assertEqual(env_from, "hi@example.dev")
        self.assertEqual(rcpts, ["bob@example.com"])
        self.assertIn("agent send", msg["X-Mailer"])
        recs = self.audit()
        self.assertEqual(recs[-1]["result"], "sent")
        self.assertEqual(recs[-1]["draft_id"], d["id"])
        self.assertEqual(recs[-1]["message_id"], "<sent-1@example.dev>")
        self.assertEqual(recs[-1]["subject"], "Hi")
        self.assertNotIn("body", recs[-1])
        self.assertNotIn("Hello Bob", (self.home / "audit.jsonl").read_text())
        # cannot be sent twice
        with self.assertRaises(ToolError):
            call_tool(self.ctx, "mail_send", {"draft_id": d["id"], "sha256": d["sha256"]})
        self.assertEqual(len(self.sent), 1)

    def test_hash_mismatch_and_missing(self):
        d = self.draft()
        with self.assertRaises(ToolError) as cm:
            call_tool(self.ctx, "mail_send", {"draft_id": d["id"], "sha256": "0" * 64})
        self.assertEqual(cm.exception.code, "hash_mismatch")
        with self.assertRaises(ToolError) as cm:
            call_tool(self.ctx, "mail_send", {"draft_id": d["id"]})
        self.assertEqual(cm.exception.code, "sha256_required")
        self.assertEqual(self.sent, [])
        self.assertEqual([r["result"] for r in self.audit()], ["refused", "refused"])

    def test_allowlist(self):
        self.cfg.send_allowlist = ["@example.com", "zed@else.org"]
        d = self.draft(to="bob@example.com", cc="zed@else.org")
        self.assertTrue(call_tool(self.ctx, "mail_send", {"draft_id": d["id"], "sha256": d["sha256"]})["result"]["sent"])
        d = self.draft(to="eve@evil.net")
        with self.assertRaises(ToolError) as cm:
            call_tool(self.ctx, "mail_send", {"draft_id": d["id"], "sha256": d["sha256"]})
        self.assertEqual(cm.exception.code, "not_allowlisted")
        self.assertEqual(len(self.sent), 1)

    def test_max_recipients(self):
        self.cfg.max_recipients = 2
        d = self.draft(to=["a@x.com", "b@x.com"], cc="c@x.com")
        with self.assertRaises(ToolError) as cm:
            call_tool(self.ctx, "mail_send", {"draft_id": d["id"], "sha256": d["sha256"]})
        self.assertEqual(cm.exception.code, "max_recipients")
        self.assertEqual(self.sent, [])

    def test_rate_limit(self):
        self.cfg.max_sends_per_hour = 1
        d1, d2 = self.draft(), self.draft()
        call_tool(self.ctx, "mail_send", {"draft_id": d1["id"], "sha256": d1["sha256"]})
        with self.assertRaises(ToolError) as cm:
            call_tool(self.ctx, "mail_send", {"draft_id": d2["id"], "sha256": d2["sha256"]})
        self.assertEqual(cm.exception.code, "rate_limited")

    def test_instructions_follow_config(self):
        r = Server(self.ctx)._initialize({})
        self.assertEqual(r["instructions"], INSTRUCTIONS_AGENT_SEND)
        self.assertIn("explicitly confirms", r["instructions"])

    def test_config_parsing(self):
        cfg = load_config(Path(self.tmp.name) / "none.env", environ={
            "ALLOW_AGENT_SEND": "true", "MAX_RECIPIENTS": "3", "SEND_ALLOWLIST": "a@b.com, @c.org",
            "MCP_HTTP_TOKEN": "tok-abcdefghijklmnop"})
        self.assertTrue(cfg.allow_agent_send)
        self.assertEqual(cfg.max_recipients, 3)
        self.assertTrue(cfg.recipient_allowed("x@C.org"))
        self.assertFalse(cfg.recipient_allowed("x@d.org"))
        self.assertEqual(cfg.http_token_env, "tok-abcdefghijklmnop")
        self.assertFalse(load_config(Path(self.tmp.name) / "none.env", environ={}).allow_agent_send)


if __name__ == "__main__":
    unittest.main()
