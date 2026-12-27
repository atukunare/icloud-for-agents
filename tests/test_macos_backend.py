import json
import subprocess
import unittest

from icloud_for_agents.backends import BackendUnavailable, make_notes_backend, make_reminders_backend
from icloud_for_agents.backends.macos import NOTES_JS, REMINDERS_JS, MacNotesBackend, MacRemindersBackend
from icloud_for_agents.config import Config
from icloud_for_agents.tools import Context, call_tool
from icloud_for_agents import ics


class Runner:
    def __init__(self, stdout="[]", rc=0, stderr=""):
        self.calls = []
        self.stdout, self.rc, self.stderr = stdout, rc, stderr

    def __call__(self, cmd, timeout=None):
        self.calls.append((cmd, timeout))
        out = self.stdout(cmd) if callable(self.stdout) else self.stdout
        return subprocess.CompletedProcess(cmd, self.rc, out, self.stderr)


class JXATest(unittest.TestCase):
    def test_args_are_one_json_argv(self):
        r = Runner("[]")
        evil = "Work'); doShellScript('rm -rf ~'); ('"
        with self.assertRaises(BackendUnavailable):  # no such list
            MacRemindersBackend(runner=r, platform="darwin").list_reminders(list_name=evil)
        cmd, timeout = r.calls[0]
        self.assertEqual(cmd[:4], ["osascript", "-l", "JavaScript", "-e"])
        self.assertEqual(cmd[4], REMINDERS_JS)            # script is a constant
        self.assertNotIn(evil, cmd[4])
        self.assertEqual(json.loads(cmd[5])["list"], evil)  # argument travels as JSON
        self.assertEqual(len(cmd), 6)
        self.assertEqual(timeout, 60)

    def test_reminders_parsing(self):
        items = [
            {"id": "r1", "name": "Pay rent\u200b", "list": "Home", "due": "2026-12-29T01:00:00.000Z",
             "due_all_day": False, "priority": 1, "flagged": True, "notes": "x" * 900,
             "completed": False, "completed_at": None},
            {"id": "r2", "name": "Someday", "list": "Home", "due": None, "due_all_day": False,
             "priority": 0, "flagged": False, "notes": None, "completed": False, "completed_at": None},
        ]
        tz = ics.get_tz("Asia/Seoul")
        out = MacRemindersBackend(display_tz=tz, runner=Runner(json.dumps(items)),
                                  platform="darwin").list_reminders(limit=10)
        r1 = out["reminders"][0]
        self.assertEqual(r1["name"], "Pay rent")                  # invisible char stripped
        self.assertEqual(r1["due"], "2026-12-29T10:00:00+09:00")  # shown in DEFAULT_TIMEZONE
        self.assertEqual(len(r1["notes"]), 500)
        self.assertTrue(r1["flagged"])
        self.assertIsNone(out["reminders"][1]["due"])
        self.assertEqual(out["total"], 2)

    def test_notes_list_and_read(self):
        notes = [{"id": "x-coredata://ABC-1/ICNote/p1", "name": "Old", "folder": "Notes",
                  "modified": "2026-01-01T00:00:00.000Z"},
                 {"id": "x-coredata://ABC-1/ICNote/p2", "name": "New", "folder": "Notes",
                  "modified": "2026-12-01T00:00:00.000Z"}]
        b = MacNotesBackend(runner=Runner(json.dumps(notes)), platform="darwin")
        self.assertEqual([n["name"] for n in b.list_notes(limit=5)], ["New", "Old"])
        note = {"id": "x-coredata://ABC-1/ICNote/p2", "name": "New", "folder": "Notes",
                "modified": "2026-12-01T00:00:00.000Z",
                "body": "<div><h1>New</h1></div><div>Buy <b>milk</b>\u202e</div>"}
        r = Runner(json.dumps(note))
        out = MacNotesBackend(runner=r, platform="darwin").read_note("x-coredata://ABC-1/ICNote/p2")
        self.assertEqual(r.calls[0][0][4], NOTES_JS)
        self.assertEqual(json.loads(r.calls[0][0][5]), {"op": "read", "id": "x-coredata://ABC-1/ICNote/p2"})
        self.assertIn("Buy milk", out["body"])
        self.assertNotIn("<b>", out["body"])
        self.assertNotIn("\u202e", out["body"])
        with self.assertRaises(ValueError):
            b.read_note("'); evil(); ('")

    def test_permission_error_is_explained(self):
        r = Runner("", rc=1, stderr="execution error: Not authorized to send Apple events to Reminders. (-1743)")
        with self.assertRaises(BackendUnavailable) as cm:
            MacRemindersBackend(runner=r, platform="darwin").list_lists()
        self.assertIn("Automation", str(cm.exception))

    def test_linux_needs_macos(self):
        for b in (make_reminders_backend("eventkit", platform="linux"),
                  make_notes_backend("applescript", platform="linux")):
            with self.assertRaises(BackendUnavailable) as cm:
                (b.list_lists() if hasattr(b, "list_lists") else b.list_notes())
            self.assertIn("needs the macOS backend", str(cm.exception))

    def test_tools_use_backend(self):
        cfg = Config(username="me@icloud.com", default_timezone="UTC",
                     reminders_backend="eventkit", notes_backend="applescript")
        ctx = Context(config=cfg, jxa_runner=Runner("[]"), platform="darwin")
        out = call_tool(ctx, "reminders_list", {})
        self.assertEqual(out["result"]["total"], 0)
        self.assertEqual(call_tool(ctx, "notes_list", {"limit": 3})["result"]["notes"], [])


if __name__ == "__main__":
    unittest.main()
