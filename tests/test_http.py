import http.client
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

from icloud_for_agents import sanitize
from icloud_for_agents.config import Config
from icloud_for_agents.drafts import Outbox
from icloud_for_agents.http_server import HTTPConfigError, is_loopback, make_server
from icloud_for_agents.server import Server
from icloud_for_agents.tools import Context

TOKEN = "t0ken-for-tests-0123456789abcdef"


class HTTPTransportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cfg = Config(username="me@icloud.com", from_addresses=["hi@example.dev"],
                     default_timezone="UTC")
        ctx = Context(config=cfg, password_provider=lambda c: "x",
                      outbox=Outbox(Path(cls.tmp.name) / "outbox"))
        cls.log = io.StringIO()
        cls.httpd = make_server(Server(ctx, log=io.StringIO()), TOKEN, "127.0.0.1", 0,
                                allowed_origins=["https://ok.example"], log=cls.log)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()
        sanitize.clear_secrets()

    def req(self, method, path="/mcp", body=None, headers=None, auth=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if auth:
            h["Authorization"] = "Bearer " + TOKEN
        h.update(headers or {})
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
        conn.request(method, path, body=data, headers=h)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp, raw

    def test_healthz_without_auth(self):
        resp, raw = self.req("GET", "/healthz", auth=False)
        self.assertEqual(resp.status, 200)
        self.assertEqual(raw, b"ok")

    def test_auth_required(self):
        resp, _ = self.req("POST", body={"jsonrpc": "2.0", "id": 1, "method": "ping"}, auth=False)
        self.assertEqual(resp.status, 401)
        self.assertTrue(resp.getheader("WWW-Authenticate").startswith("Bearer"))
        resp, _ = self.req("POST", body={"jsonrpc": "2.0", "id": 1, "method": "ping"}, auth=False,
                           headers={"Authorization": "Bearer wrong"})
        self.assertEqual(resp.status, 401)
        resp, _ = self.req("POST", body={"jsonrpc": "2.0", "id": 1, "method": "ping"}, auth=False,
                           headers={"Authorization": "Basic " + TOKEN})
        self.assertEqual(resp.status, 401)

    def test_initialize_issues_session_and_tools_list(self):
        resp, raw = self.req("POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                           "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "application/json")
        sid = resp.getheader("Mcp-Session-Id")
        self.assertRegex(sid, r"^[0-9a-f]{32}$")
        self.assertEqual(json.loads(raw)["result"]["serverInfo"]["name"], "icloud-for-agents")
        resp, raw = self.req("POST", body={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                             headers={"Mcp-Session-Id": sid, "MCP-Protocol-Version": "2025-06-18"})
        self.assertEqual(resp.status, 200)
        names = {t["name"] for t in json.loads(raw)["result"]["tools"]}
        for n in ("mail_reply", "mail_send", "briefing", "notes_read"):
            self.assertIn(n, names)
        # unknown session ids are accepted (stateless server, e.g. after a restart)
        resp, _ = self.req("POST", body={"jsonrpc": "2.0", "id": 3, "method": "ping"},
                           headers={"Mcp-Session-Id": "deadbeef"})
        self.assertEqual(resp.status, 200)

    def test_notification_and_response_get_202(self):
        resp, raw = self.req("POST", body={"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(resp.status, 202)
        self.assertEqual(raw, b"")
        resp, raw = self.req("POST", body={"jsonrpc": "2.0", "id": 9, "result": {}})
        self.assertEqual(resp.status, 202)

    def test_get_and_delete_are_405(self):
        resp, _ = self.req("GET")
        self.assertEqual(resp.status, 405)
        resp, _ = self.req("DELETE")
        self.assertEqual(resp.status, 405)
        resp, _ = self.req("GET", "/other")
        self.assertEqual(resp.status, 404)

    def test_origin_checked(self):
        body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        resp, _ = self.req("POST", body=body, headers={"Origin": "https://evil.example"})
        self.assertEqual(resp.status, 403)
        resp, _ = self.req("POST", body=body, headers={"Origin": "https://ok.example"})
        self.assertEqual(resp.status, 200)

    def test_bad_requests(self):
        resp, raw = self.req("POST", body=b"{not json")
        self.assertEqual(resp.status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], -32700)
        resp, _ = self.req("POST", body={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                           headers={"Content-Type": "text/plain"})
        self.assertEqual(resp.status, 415)
        resp, _ = self.req("POST", body={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                           headers={"MCP-Protocol-Version": "1999-01-01"})
        self.assertEqual(resp.status, 400)

    def test_body_limit(self):
        # Claimed size over 1 MB is refused before the body is read.
        resp, _ = self.req("POST", body=b"{}", headers={"Content-Length": str(1024 * 1024 + 1)})
        self.assertEqual(resp.status, 413)

    def test_tool_call_over_http(self):
        resp, raw = self.req("POST", body={"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                           "params": {"name": "icloud_status", "arguments": {}}})
        self.assertEqual(resp.status, 200)
        res = json.loads(raw)["result"]
        self.assertFalse(res["isError"])
        self.assertFalse(res["structuredContent"]["config"]["agent_send"]["enabled"])

    def test_logs_have_no_token_or_body(self):
        self.req("POST", body={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"secret": "zzz"}})
        text = self.log.getvalue()
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("zzz", text)
        self.assertIn("POST /mcp 200", text)


class BindTest(unittest.TestCase):
    def test_remote_bind_needs_flag(self):
        ctx = Context(config=Config())
        with self.assertRaises(HTTPConfigError):
            make_server(Server(ctx, log=io.StringIO()), TOKEN, "0.0.0.0", 0)
        with self.assertRaises(HTTPConfigError):
            make_server(Server(ctx, log=io.StringIO()), "short", "127.0.0.1", 0)
        sanitize.clear_secrets()

    def test_is_loopback(self):
        self.assertTrue(is_loopback("127.0.0.1"))
        self.assertTrue(is_loopback("::1"))
        self.assertTrue(is_loopback("localhost"))
        self.assertFalse(is_loopback("0.0.0.0"))
        self.assertFalse(is_loopback("192.168.1.2"))


if __name__ == "__main__":
    unittest.main()
