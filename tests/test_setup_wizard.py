import os, stat, tempfile, unittest, io
from pathlib import Path
from icloud_for_agents.setup_wizard import run_setup
from icloud_for_agents.config import parse_env_text


class FakeProc:
    def __init__(self, rc): self.returncode = rc


class SetupWizardTest(unittest.TestCase):
    def _run(self, inputs, pw, keychain_rc=0, use_keychain=True, login_error=None):
        d = tempfile.mkdtemp()
        path = Path(d) / "cfg" / "config.env"
        answers = iter(inputs)
        pws = iter(pw)
        calls = []
        def runner(cmd):
            calls.append(cmd); return FakeProc(keychain_rc)
        out = io.StringIO()
        rc = run_setup(stdout=out, input_fn=lambda _p: next(answers), password_fn=lambda _p: next(pws),
                       runner=runner, use_keychain=use_keychain, test_login=lambda: login_error, path=path,
                       platform="linux")
        return rc, path, out.getvalue(), calls

    def test_keychain_flow(self):
        rc, path, out, calls = self._run(["me@icloud.com", "hi@example.com", ""], ["abcd-efgh-ijkl-mnop"])
        self.assertEqual(rc, 0)
        vals = parse_env_text(path.read_text())
        self.assertEqual(vals["ICLOUD_USERNAME"], "me@icloud.com")
        self.assertEqual(vals["FROM_ADDRESSES"], "hi@example.com")
        self.assertEqual(vals["DEFAULT_TIMEZONE"], "Asia/Seoul")
        self.assertNotIn("ICLOUD_APP_PASSWORD", vals)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertNotIn("abcd-efgh-ijkl-mnop", out)
        self.assertEqual(calls[0][:2], ["security", "add-generic-password"])

    def test_file_fallback_and_retries(self):
        rc, path, out, _ = self._run(["not-an-email", "me@icloud.com", "", "UTC"],
                                     ["wrong", "abcdefghijklmnop"], use_keychain=False)
        self.assertEqual(rc, 0)
        vals = parse_env_text(path.read_text())
        self.assertEqual(vals["ICLOUD_APP_PASSWORD"], "abcdefghijklmnop")
        self.assertEqual(vals["FROM_ADDRESSES"], "me@icloud.com")
        self.assertEqual(vals["DEFAULT_TIMEZONE"], "UTC")
        self.assertNotIn("abcdefghijklmnop", out)

    def test_login_failure_reported(self):
        rc, _, out, _ = self._run(["me@icloud.com", "", ""], ["abcd-efgh-ijkl-mnop"], login_error="bad")
        self.assertEqual(rc, 1)
        self.assertIn("Login failed", out)


class TimezoneTest(unittest.TestCase):
    def test_resolve(self):
        from icloud_for_agents.setup_wizard import resolve_timezone
        self.assertEqual(resolve_timezone("Asia/Seoul"), "Asia/Seoul")
        self.assertEqual(resolve_timezone("shanghai"), "Asia/Shanghai")
        self.assertEqual(resolve_timezone("Seoul"), "Asia/Seoul")
        self.assertIsNone(resolve_timezone("nowhere-land"))


if __name__ == "__main__":
    unittest.main()
