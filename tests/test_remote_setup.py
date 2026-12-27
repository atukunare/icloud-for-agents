import io
import os
import plistlib
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from icloud_for_agents import service
from icloud_for_agents.config import load_file_values, parse_env_text, update_config_file
from icloud_for_agents.setup_wizard import run_setup


class FakeOps:
    def __init__(self, cloudflared="/opt/homebrew/bin/cloudflared", url="https://abc-def.trycloudflare.com",
                 token=None):
        self.cloudflared, self.url, self.token = cloudflared, url, token
        self.calls = []

    def existing_token(self, path):
        return self.token

    def store_token(self, token, path):
        self.calls.append(("store_token", token))
        return "Keychain"

    def install_server(self, port):
        self.calls.append(("install_server", port))
        return Path("/Users/me/Library/LaunchAgents/com.atukunare.icloud-for-agents.plist")

    def wait_health(self, port):
        return True

    def find_cloudflared(self):
        return self.cloudflared

    def install_tunnel(self, cf, port):
        self.calls.append(("install_tunnel", cf, port))

    def wait_tunnel_url(self):
        return self.url


class RemoteSetupTest(unittest.TestCase):
    def run_setup(self, answers, platform="darwin", ops=None):
        d = tempfile.mkdtemp()
        path = Path(d) / "config.env"
        it = iter(["me@icloud.com", "hi@example.dev", "Asia/Seoul"] + answers)
        out = io.StringIO()
        ops = ops or FakeOps()
        rc = run_setup(stdout=out, input_fn=lambda _p: next(it), password_fn=lambda _p: "abcd-efgh-ijkl-mnop",
                       runner=lambda c: subprocess.CompletedProcess(c, 0, "", ""), use_keychain=True,
                       test_login=lambda: None, path=path, platform=platform, remote_ops=ops)
        return rc, parse_env_text(path.read_text()), out.getvalue(), ops

    def test_mac_defaults_enable_everything(self):
        # send? [y/N] -> default no; remote? [Y/n] -> default yes; tunnel? [Y/n] -> default yes
        rc, vals, out, ops = self.run_setup([])
        self.assertEqual(rc, 0)
        self.assertEqual(vals["ALLOW_AGENT_SEND"], "false")
        self.assertEqual(vals["ICLOUD_REMINDERS_BACKEND"], "eventkit")
        self.assertEqual(vals["ICLOUD_NOTES_BACKEND"], "none")  # Notes is opt-in
        names = [c[0] for c in ops.calls]
        self.assertEqual(names, ["store_token", "install_server", "install_tunnel"])
        token = ops.calls[0][1]
        self.assertGreaterEqual(len(token), 40)
        self.assertIn("Give these two values to your assistant", out)
        self.assertIn("https://abc-def.trycloudflare.com/mcp", out)
        self.assertEqual(out.count(token), 1)  # printed once
        self.assertNotIn("abcd-efgh-ijkl-mnop", out)

    def test_mac_agent_send_yes_and_no_tunnel(self):
        rc, vals, out, ops = self.run_setup(["y", "", "n"])
        self.assertEqual(vals["ALLOW_AGENT_SEND"], "true")
        self.assertEqual([c[0] for c in ops.calls], ["store_token", "install_server"])

    def test_mac_without_cloudflared(self):
        rc, vals, out, ops = self.run_setup([], ops=FakeOps(cloudflared=None))
        self.assertEqual(rc, 0)
        self.assertIn("brew install cloudflared", out)
        self.assertIn("setup` again", out)
        self.assertIn("Give these two values", out)

    def test_existing_token_reused(self):
        rc, vals, out, ops = self.run_setup([], ops=FakeOps(token="existing-token-abcdefgh"))
        self.assertNotIn("store_token", [c[0] for c in ops.calls])
        self.assertIn("existing-token-abcdefgh", out)

    def test_linux_defaults_to_no_remote(self):
        rc, vals, out, ops = self.run_setup([], platform="linux")
        self.assertEqual(rc, 0)
        self.assertEqual(ops.calls, [])
        self.assertNotIn("ICLOUD_REMINDERS_BACKEND", vals)
        rc, vals, out, ops = self.run_setup(["n", "y"], platform="linux")
        self.assertEqual([c[0] for c in ops.calls], ["store_token"])
        self.assertIn("serve --http", out)


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.old_home = os.environ.get("ICLOUD_FOR_AGENTS_HOME")
        os.environ["ICLOUD_FOR_AGENTS_HOME"] = str(self.dir / "home")

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("ICLOUD_FOR_AGENTS_HOME", None)
        else:
            os.environ["ICLOUD_FOR_AGENTS_HOME"] = self.old_home
        self.tmp.cleanup()

    def test_token_in_config_file_without_keychain(self):
        path = self.dir / "home" / "config.env"
        update_config_file(path, {"ICLOUD_USERNAME": "me@icloud.com"})
        where = service.store_token("tok" * 15, path=path, use_keychain=False)
        self.assertIn("MCP_HTTP_TOKEN", where)
        vals = load_file_values(path)
        self.assertEqual(vals["MCP_HTTP_TOKEN"], "tok" * 15)
        self.assertEqual(vals["ICLOUD_USERNAME"], "me@icloud.com")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        service.store_token("new" * 15, path=path, use_keychain=False)
        self.assertEqual(path.read_text().count("MCP_HTTP_TOKEN"), 1)

    def test_token_in_keychain_removes_file_copy(self):
        path = self.dir / "home" / "config.env"
        update_config_file(path, {"MCP_HTTP_TOKEN": "old"})
        calls = []
        runner = lambda c: (calls.append(c), subprocess.CompletedProcess(c, 0, "", ""))[1]
        where = service.store_token("t" * 43, path=path, runner=runner, use_keychain=True)
        self.assertIn("Keychain", where)
        self.assertEqual(calls[0][:5], ["security", "add-generic-password", "-U", "-s",
                                        "icloud-for-agents-http"])
        self.assertNotIn("MCP_HTTP_TOKEN", load_file_values(path))

    def test_generate_token(self):
        a, b = service.generate_token(), service.generate_token()
        self.assertNotEqual(a, b)
        self.assertGreaterEqual(len(a), 43)

    def test_plists(self):
        p = service.server_plist(8765, python="/usr/bin/python3")
        self.assertEqual(p["Label"], "com.atukunare.icloud-for-agents")
        self.assertTrue(p["KeepAlive"])
        self.assertEqual(p["ProgramArguments"][:5], ["/usr/bin/python3", "-m", "icloud_for_agents",
                                                     "serve", "--http"])
        self.assertIn("127.0.0.1", p["ProgramArguments"])
        t = service.tunnel_plist("/opt/homebrew/bin/cloudflared", 8765)
        self.assertEqual(t["ProgramArguments"][-2:], ["--url", "http://127.0.0.1:8765"])
        self.assertIn("--config", t["ProgramArguments"])  # never ~/.cloudflared/config.yml
        self.assertIn("http2", t["ProgramArguments"])
        plistlib.dumps(p)
        plistlib.dumps(t)

    def test_load_plist_runs_launchctl(self):
        calls = []
        runner = lambda c: (calls.append(c), subprocess.CompletedProcess(c, 0, "", ""))[1]
        path = service.install_server_service(8765, directory=self.dir / "LaunchAgents",
                                              runner=runner, platform="darwin")
        self.assertTrue(path.exists())
        self.assertEqual(plistlib.loads(path.read_bytes())["Label"], service.LABEL)
        self.assertEqual(calls[0][:2], ["launchctl", "bootout"])
        self.assertEqual(calls[1][:2], ["launchctl", "bootstrap"])
        removed = service.uninstall_services(directory=self.dir / "LaunchAgents", runner=runner,
                                             platform="darwin")
        self.assertEqual(removed, [path])

    def test_install_service_is_mac_only(self):
        with self.assertRaises(service.ServiceError):
            service.install_server_service(8765, directory=self.dir, platform="linux")

    def test_tunnel_url_from_log(self):
        log = self.dir / "tunnel.log"
        self.assertIsNone(service.read_tunnel_url(log))
        log.write_text("INF Requesting new quick Tunnel on trycloudflare.com...\n"
                       "ERR failed https://api.trycloudflare.com\n"
                       "INF |  https://first-one.trycloudflare.com  |\n"
                       "INF |  https://second-two.trycloudflare.com  |\n")
        self.assertEqual(service.read_tunnel_url(log), "https://second-two.trycloudflare.com")
        self.assertEqual(service.wait_for_tunnel_url(log, timeout=0), "https://second-two.trycloudflare.com")

    def test_find_cloudflared(self):
        self.assertEqual(service.find_cloudflared(which=lambda n: "/usr/bin/cloudflared"), "/usr/bin/cloudflared")
        self.assertEqual(service.find_cloudflared(which=lambda n: None,
                                                  exists=lambda p: p == "/opt/homebrew/bin/cloudflared"),
                         "/opt/homebrew/bin/cloudflared")
        self.assertIsNone(service.find_cloudflared(which=lambda n: None, exists=lambda p: False))

    def test_box(self):
        box = service.credentials_box("https://x.trycloudflare.com/mcp", "TOKEN123")
        self.assertIn("https://x.trycloudflare.com/mcp", box)
        self.assertIn("TOKEN123", box)
        widths = {len(l) for l in box.splitlines()}
        self.assertEqual(len(widths), 1)


if __name__ == "__main__":
    unittest.main()


class PickPortTest(unittest.TestCase):
    def test_skips_busy_ports_but_keeps_ours(self):
        from icloud_for_agents.service import pick_port
        busy = {8765, 8766}
        self.assertEqual(pick_port(8765, free=lambda p: p not in busy, ours=lambda p: False), 8767)
        self.assertEqual(pick_port(8765, free=lambda p: False, ours=lambda p: p == 8766), 8766)
        with self.assertRaises(RuntimeError):
            pick_port(8765, span=2, free=lambda p: False, ours=lambda p: False)
