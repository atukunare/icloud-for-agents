import tempfile
import unittest
from pathlib import Path

from icloud_for_agents.config import Config
from icloud_for_agents.drafts import Outbox, content_hash
from icloud_for_agents.reply import build_reply, quote_body, reply_subject
from icloud_for_agents.tools import Context, call_tool

OWN = ["me@icloud.com", "hello@example.dev"]

RAW = (
    "From: Bob Kim <bob@partner.com>\r\n"
    "To: Hello <hello@example.dev>, carol@partner.com\r\n"
    "Cc: me@icloud.com, dave@other.org\r\n"
    "Subject: Project update\r\n"
    "Date: Sun, 27 Dec 2026 10:00:00 +0900\r\n"
    "Message-ID: <orig-1@partner.com>\r\n"
    "References: <root-0@partner.com>\r\n"
    "Content-Type: text/plain; charset=utf-8\r\n"
    "\r\n"
    "Line one\r\nLine two\u200b\r\n"
).encode("utf-8")


class ReplyBuildTest(unittest.TestCase):
    def test_basic_reply(self):
        r = build_reply(RAW, "Thanks!", OWN)
        self.assertEqual(r["to"], ["Bob Kim <bob@partner.com>"])
        self.assertEqual(r["cc"], [])
        self.assertEqual(r["subject"], "Re: Project update")
        self.assertEqual(r["in_reply_to"], "<orig-1@partner.com>")
        self.assertEqual(r["references"], "<root-0@partner.com> <orig-1@partner.com>")
        # sent to the custom-domain address, so the reply comes from it
        self.assertEqual(r["from_address"], "hello@example.dev")
        self.assertTrue(r["body"].startswith("Thanks!\n\n"))
        self.assertIn("wrote:\n> Line one\n> Line two", r["body"])
        self.assertNotIn("\u200b", r["body"])

    def test_reply_all_excludes_own(self):
        r = build_reply(RAW, "x", OWN, reply_all=True)
        self.assertEqual(r["to"], ["Bob Kim <bob@partner.com>"])
        self.assertEqual(r["cc"], ["carol@partner.com", "dave@other.org"])

    def test_reply_to_header_and_explicit_from(self):
        raw = RAW.replace(b"Subject:", b"Reply-To: list@partner.com\r\nSubject:")
        r = build_reply(raw, "x", OWN, from_address="me@icloud.com")
        self.assertEqual(r["to"], ["list@partner.com"])
        self.assertEqual(r["from_address"], "me@icloud.com")

    def test_default_from_is_first_when_not_addressed_to_us(self):
        raw = RAW.replace(b"To: Hello <hello@example.dev>, carol@partner.com", b"To: team@partner.com")
        raw = raw.replace(b"Cc: me@icloud.com, dave@other.org", b"Cc: dave@other.org")
        self.assertEqual(build_reply(raw, "x", OWN)["from_address"], "me@icloud.com")

    def test_no_double_re(self):
        self.assertEqual(reply_subject("Re: hi"), "Re: hi")
        self.assertEqual(reply_subject("RE: hi"), "RE: hi")
        self.assertEqual(reply_subject("hi"), "Re: hi")
        self.assertEqual(reply_subject(""), "Re:")

    def test_quote_limit(self):
        q = quote_body("a" * 5000)
        self.assertEqual(q.split("\n")[0], "> " + "a" * 2000)
        self.assertTrue(q.endswith("> [...]"))


class FakeMailbox:
    def fetch_raw(self, folder, uid):
        self.last = (folder, uid)
        return RAW

    def close(self):
        pass


class ReplyToolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = Config(username="me@icloud.com", from_addresses=OWN, default_timezone="UTC")
        self.ctx = Context(config=cfg, password_provider=lambda c: "x",
                           mailbox_factory=lambda ctx: FakeMailbox(),
                           outbox=Outbox(Path(self.tmp.name) / "outbox"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_tool_creates_threaded_draft(self):
        out = call_tool(self.ctx, "mail_reply", {"uid": 42, "body": "Sounds good."})
        self.assertTrue(out["untrusted"])
        d = out["result"]
        self.assertEqual(d["from"], "hello@example.dev")
        self.assertEqual(d["subject"], "Re: Project update")
        self.assertEqual(d["in_reply_to"], "<orig-1@partner.com>")
        self.assertIn("approve %s" % d["id"], d["next_step"])
        draft = self.ctx.outbox().load(d["id"])
        mime = draft.to_mime()
        self.assertEqual(mime["In-Reply-To"], "<orig-1@partner.com>")
        self.assertEqual(mime["References"], "<root-0@partner.com> <orig-1@partner.com>")
        # reply headers are covered by the hash
        data = dict(draft.data)
        data["in_reply_to"] = "<other@x>"
        self.assertNotEqual(content_hash(data), draft.sha256)

    def test_old_drafts_hash_unchanged(self):
        d = self.ctx.outbox().create(to="a@b.com", subject="s", body="b",
                                     from_address="me@icloud.com", allowed_from=OWN)
        self.assertNotIn("in_reply_to", d.data)
        self.assertEqual(self.ctx.outbox().load(d.id).sha256, d.sha256)


if __name__ == "__main__":
    unittest.main()
