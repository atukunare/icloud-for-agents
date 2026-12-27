import unittest

from icloud_for_agents import mail

MULTIPART = (
    b"From: =?UTF-8?B?7ZmN6ri464+Z?= <hong@example.com>\r\n"
    b"To: me@icloud.com\r\n"
    b"Subject: =?UTF-8?B?7JWI64WV7ZWY7IS47JqU?= hello\r\n"
    b"Date: Sun, 27 Dec 2026 10:00:00 +0900\r\n"
    b"Message-ID: <abc@example.com>\r\n"
    b"MIME-Version: 1.0\r\n"
    b"Content-Type: multipart/mixed; boundary=\"MIX\"\r\n"
    b"\r\n"
    b"--MIX\r\n"
    b"Content-Type: multipart/alternative; boundary=\"ALT\"\r\n"
    b"\r\n"
    b"--ALT\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n"
    b"Content-Transfer-Encoding: quoted-printable\r\n"
    b"\r\n"
    b"Plain body =E2=80=8Bwith zero width\r\n"
    b"--ALT\r\n"
    b"Content-Type: text/html; charset=utf-8\r\n"
    b"\r\n"
    b"<p>HTML body</p>\r\n"
    b"--ALT--\r\n"
    b"--MIX\r\n"
    b"Content-Type: application/pdf; name=\"invoice.pdf\"\r\n"
    b"Content-Disposition: attachment; filename=\"invoice.pdf\"\r\n"
    b"Content-Transfer-Encoding: base64\r\n"
    b"\r\n"
    b"JVBERi0xLjQK\r\n"
    b"--MIX--\r\n"
)

HTML_ONLY = (
    b"From: a@example.com\r\nTo: b@example.com\r\nSubject: html\r\n"
    b"MIME-Version: 1.0\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
    b"<html><head><style>p{color:red}</style><script>alert(1)</script></head>"
    b"<body><h1>Title</h1><p>Para &amp; more</p><a href=\"https://example.com/x\">link</a>"
    b"<ul><li>one</li><li>two</li></ul></body></html>\r\n"
)


class ParseMessageTest(unittest.TestCase):
    def test_multipart_prefers_plain_and_lists_attachments(self):
        parsed = mail.parse_message(MULTIPART)
        self.assertEqual(parsed["body_format"], "text/plain")
        self.assertEqual(parsed["body"].strip(), "Plain body with zero width")
        self.assertEqual(parsed["invisible_chars_removed"], 1)
        self.assertEqual(parsed["headers"]["subject"], "안녕하세요 hello")
        self.assertEqual(parsed["headers"]["from"], "홍길동 <hong@example.com>")
        self.assertEqual(parsed["date_iso"], "2026-12-27T10:00:00+09:00")
        self.assertEqual(parsed["attachments"],
                         [{"filename": "invoice.pdf", "content_type": "application/pdf", "size": 9}])

    def test_html_only_converted(self):
        parsed = mail.parse_message(HTML_ONLY)
        body = parsed["body"]
        self.assertEqual(parsed["body_format"], "text/html->text")
        self.assertIn("Title", body)
        self.assertIn("Para & more", body)
        self.assertIn("link <https://example.com/x>", body)
        self.assertIn("- one", body)
        self.assertNotIn("alert", body)
        self.assertNotIn("color", body)

    def test_header_block(self):
        hdr = mail.parse_header_block("From: x@example.com\r\nSubject: Hi\u200b\r\n\r\n".encode("utf-8"))
        self.assertEqual(hdr["subject"], "Hi")
        self.assertIsNone(hdr["date_iso"])


class ImapHelpersTest(unittest.TestCase):
    def test_mutf7_rfc3501_example(self):
        self.assertEqual(mail.decode_mutf7("~peter/mail/&U,BTFw-/&ZeVnLIqe-"), "~peter/mail/台北/日本語")
        self.assertEqual(mail.encode_mutf7("~peter/mail/台北/日本語"), "~peter/mail/&U,BTFw-/&ZeVnLIqe-")

    def test_mutf7_roundtrip_and_ampersand(self):
        for name in ("받은편지함", "Tom & Jerry", "INBOX", "Ünïcödé/😀"):
            self.assertEqual(mail.decode_mutf7(mail.encode_mutf7(name)), name)
        self.assertEqual(mail.encode_mutf7("A&B"), "A&-B")

    def test_parse_list(self):
        data = [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\Drafts) "/" Drafts',
            b'(\\Noselect \\HasChildren) "/" "&rBzHeNP0s1Q-"',
            (b'(\\HasNoChildren) "/" {11}', b'Sent Things'),
        ]
        folders = mail.parse_list_response(data)
        self.assertEqual([f["name"] for f in folders], ["INBOX", "Drafts", "개인폴더", "Sent Things"])
        self.assertFalse(folders[2]["selectable"])
        self.assertIn("\\Drafts", folders[1]["flags"])

    def test_parse_fetch_with_trailing_flags(self):
        data = [
            (b'1 (UID 42 RFC822.SIZE 120 BODY[HEADER.FIELDS (FROM SUBJECT)] {30}',
             b"From: a@b.c\r\nSubject: One\r\n\r\n"),
            b' FLAGS (\\Seen \\Flagged))',
            (b'2 (UID 43 FLAGS () RFC822.SIZE 99 BODY[HEADER.FIELDS (FROM SUBJECT)] {30}',
             b"From: d@e.f\r\nSubject: Two\r\n\r\n"),
            b')',
        ]
        recs = mail.parse_fetch_response(data)
        self.assertEqual([r["uid"] for r in recs], [42, 43])
        self.assertEqual(recs[0]["flags"], ["\\Seen", "\\Flagged"])
        self.assertEqual(recs[1]["flags"], [])
        self.assertEqual(recs[0]["size"], 120)
        self.assertTrue(recs[1]["literal"].startswith(b"From: d@e.f"))

    def test_search_criteria(self):
        tokens, lit = mail.build_search_criteria(from_="bob@example.com", since="2026-12-01", unread=True)
        self.assertEqual(tokens, ["SINCE", "01-Dec-2026", "UNSEEN", "FROM", '"bob@example.com"'])
        self.assertIsNone(lit)
        tokens, lit = mail.build_search_criteria(subject="청구서")
        self.assertEqual(tokens, ["CHARSET", "UTF-8", "SUBJECT"])
        self.assertEqual(lit, "청구서".encode("utf-8"))
        self.assertEqual(mail.build_search_criteria(), (["ALL"], None))
        with self.assertRaises(mail.MailError):
            mail.build_search_criteria(from_="홍", subject="청구서")
        with self.assertRaises(mail.MailError):
            mail.build_search_criteria(subject='x"\r\nA1 DELETE INBOX')
        with self.assertRaises(mail.MailError):
            mail.imap_date("12/01/2026")

    def test_quote(self):
        self.assertEqual(mail.quote_imap('a"b\\c'), '"a\\"b\\\\c"')
        self.assertEqual(mail.mailbox_arg("Sent Messages"), '"Sent Messages"')


class FakeImap:
    """In-memory imaplib stand-in that records commands."""

    def __init__(self):
        self.commands = []
        self.logins = []
        self.literal = None

    def login(self, user, password):
        self.logins.append(user)
        if user != "me":
            import imaplib
            raise imaplib.IMAP4.error("bad")
        return "OK", [b"ok"]

    def select(self, mailbox, readonly=False):
        self.commands.append(("SELECT", mailbox, readonly))
        return "OK", [b"2"]

    def uid(self, command, *args):
        self.commands.append((command,) + args)
        if command == "SEARCH":
            return "OK", [b"5 7"]
        if command == "FETCH" and "RFC822.SIZE)" in args[1]:
            return "OK", [b'1 (UID 7 FLAGS () RFC822.SIZE 50)']
        if command == "FETCH" and "BODY.PEEK[]" in args[1]:
            return "OK", [(b'1 (UID 7 FLAGS () BODY[] {40}', b"Subject: hi\r\n\r\nbody text\r\n"), b")"]
        if command == "FETCH":
            return "OK", [
                (b'1 (UID 7 FLAGS () RFC822.SIZE 50 BODY[HEADER.FIELDS (FROM)] {20}', b"Subject: seven\r\n\r\n"),
                b")",
                (b'2 (UID 5 FLAGS (\\Seen) RFC822.SIZE 40 BODY[HEADER.FIELDS (FROM)] {20}', b"Subject: five\r\n\r\n"),
                b")",
            ]
        raise AssertionError(command)

    def logout(self):
        pass


class MailboxTest(unittest.TestCase):
    def setUp(self):
        from icloud_for_agents.config import Config
        self.fake = FakeImap()
        self.box = mail.ImapMailbox(Config(username="me@icloud.com"), "pw",
                                    imap_factory=lambda h, p: self.fake)

    def test_search_read_only_and_peek(self):
        res = self.box.search(unread=None, limit=10)
        self.assertEqual([m["uid"] for m in res["messages"]], [7, 5])
        self.assertEqual(res["messages"][0]["subject"], "seven")
        self.assertTrue(res["messages"][0]["unread"])
        self.assertFalse(res["messages"][1]["unread"])
        self.assertEqual(self.fake.commands[0], ("SELECT", '"INBOX"', True))
        self.assertIn("BODY.PEEK[HEADER.FIELDS", self.fake.commands[2][2])

    def test_read_uses_peek(self):
        res = self.box.read("INBOX", 7)
        self.assertEqual(res["body"].strip(), "body text")
        fetches = [c for c in self.fake.commands if c[0] == "FETCH"]
        self.assertTrue(all("PEEK" in c[2] or "BODY" not in c[2] for c in fetches))
        self.assertEqual(self.fake.logins, ["me"])

    def test_login_falls_back_to_full_address(self):
        from icloud_for_agents.config import Config
        fake = FakeImap()
        box = mail.ImapMailbox(Config(username="other@icloud.com"), "pw", imap_factory=lambda h, p: fake)
        with self.assertRaises(mail.MailError):
            box.connect()
        self.assertEqual(fake.logins, ["other", "other@icloud.com"])


if __name__ == "__main__":
    unittest.main()
