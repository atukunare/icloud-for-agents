import json
import os
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from icloud_for_agents import drafts

ALLOWED = ["hello@example.dev", "me@icloud.com"]


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


class DraftTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.outbox = drafts.Outbox(Path(self.tmp.name) / "outbox", clock=self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, **kw):
        args = dict(to=["Bob <bob@example.com>"], cc="carol@example.com", subject="Hi",
                    body="Hello\r\nthere", from_address="Hello@Example.dev", allowed_from=ALLOWED)
        args.update(kw)
        return self.outbox.create(**args)

    def test_create_hash_and_file(self):
        d = self.make()
        self.assertRegex(d.id, r"^d_[0-9a-f]{16}$")
        self.assertEqual(d.data["body"], "Hello\nthere")
        self.assertEqual(d.data["to"], ["Bob <bob@example.com>"])
        self.assertEqual(d.data["cc"], ["carol@example.com"])
        self.assertEqual(d.sha256, drafts.content_hash(d.data))
        self.assertEqual(d.data["expires_at"], "2026-12-28T12:00:00Z")
        path = self.outbox.dir / ("%s.json" % d.id)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        loaded = self.outbox.load(d.id)
        self.assertEqual(loaded.sha256, d.sha256)

    def test_hash_is_canonical(self):
        d = self.make()
        same = dict(d.data)
        same["status"] = "whatever"  # metadata is not part of the hash
        self.assertEqual(drafts.content_hash(same), d.sha256)
        changed = dict(d.data, body="Hello\nthere!")
        self.assertNotEqual(drafts.content_hash(changed), d.sha256)

    def test_tamper_detected(self):
        d = self.make()
        path = self.outbox.dir / ("%s.json" % d.id)
        data = json.loads(path.read_text())
        data["to"] = ["attacker@example.net"]
        path.write_text(json.dumps(data))
        with self.assertRaises(drafts.DraftIntegrityError):
            self.outbox.load(d.id)

    def test_verify_against_shown_hash(self):
        d = self.make()
        self.outbox.verify(d.id, d.sha256)
        with self.assertRaises(drafts.DraftIntegrityError):
            self.outbox.verify(d.id, "0" * 64)

    def test_expiry(self):
        d = self.make()
        self.clock.now += timedelta(hours=23, minutes=59)
        self.outbox.load(d.id)
        self.clock.now += timedelta(minutes=1)
        with self.assertRaises(drafts.DraftExpired):
            self.outbox.load(d.id)
        self.assertEqual(self.outbox.list(), [])
        self.assertEqual(self.outbox.list(include_expired=True)[0]["status"], "expired")

    def test_extended_expiry_rejected_even_with_valid_hash(self):
        d = self.make()
        path = self.outbox.dir / ("%s.json" % d.id)
        data = json.loads(path.read_text())
        data["expires_at"] = "2027-12-28T12:00:00Z"
        data["sha256"] = drafts.content_hash(data)
        path.write_text(json.dumps(data))
        with self.assertRaises(drafts.DraftIntegrityError):
            self.outbox.load(d.id)

    def test_from_must_be_allowed(self):
        with self.assertRaises(drafts.DraftError):
            self.make(from_address="someone@else.com")
        with self.assertRaises(drafts.DraftError):
            self.make(from_address="a@example.dev, hello@example.dev")

    def test_header_injection_and_bad_addresses(self):
        with self.assertRaises(drafts.DraftError):
            self.make(subject="Hi\r\nBcc: victim@example.com")
        with self.assertRaises(drafts.DraftError):
            self.make(to=["bob@example.com\r\nBcc: x@y.z"])
        with self.assertRaises(drafts.DraftError):
            self.make(to=["not-an-address"])
        with self.assertRaises(drafts.DraftError):
            self.make(to=[])

    def test_bad_ids(self):
        for bad in ("../../etc/passwd", "d_123", "", "d_" + "g" * 16):
            with self.assertRaises(drafts.DraftNotFound):
                self.outbox.load(bad)

    def test_mark_sent_prevents_reuse(self):
        d = self.make()
        self.outbox.mark_sent(d, "<x@example.dev>")
        with self.assertRaises(drafts.DraftAlreadySent):
            self.outbox.load(d.id)
        self.assertTrue((self.outbox.sent_dir / ("%s.json" % d.id)).exists())

    def test_mime(self):
        d = self.make(body="안녕하세요")
        msg = d.to_mime()
        self.assertEqual(msg["From"], "Hello@Example.dev")
        self.assertEqual(msg["To"], "Bob <bob@example.com>")
        self.assertEqual(msg["Cc"], "carol@example.com")
        self.assertTrue(msg["Message-ID"].endswith("@Example.dev>"))
        self.assertEqual(msg.get_content().strip(), "안녕하세요")
        self.assertEqual(d.recipients(), ["bob@example.com", "carol@example.com"])

    def test_render_reveals_hidden_characters(self):
        d = self.make(body="visible\u200bhidden\x1b[2J")
        shown = d.render()
        self.assertIn("visible<U+200B>hidden<U+001B>[2J", shown)
        self.assertIn("WARNING: 2 invisible", shown)
        self.assertIn(d.sha256, shown)


if __name__ == "__main__":
    unittest.main()
