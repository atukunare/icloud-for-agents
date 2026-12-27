"""Interactive first-run setup: `icloud-for-agents setup`.

Asks for the Apple ID and the app-specific password, writes
~/.icloud-for-agents/config.env (mode 600), stores the password in the macOS
Keychain when available (otherwise in config.env), and tests the IMAP login.
The password is read with getpass, so it is never echoed or printed.

Then it offers remote access for hosted AI assistants. On macOS this is the
default and fully automatic: it creates the HTTP token, installs and starts
the launchd service, optionally starts a Cloudflare quick tunnel, and prints
the URL and token once in a box. It also asks whether the assistant may send
mail after confirming in chat (ALLOW_AGENT_SEND, default no).
"""

from __future__ import annotations

import getpass
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional, TextIO

from .config import (DEFAULT_HTTP_PORT, DEFAULT_KEYCHAIN_SERVICE, config_path, load_config,
                     update_config_file, write_private_file)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
APP_PW_RE = re.compile(r"^[a-z]{4}-?[a-z]{4}-?[a-z]{4}-?[a-z]{4}$")

Runner = Callable[[List[str]], "subprocess.CompletedProcess"]


def _run(cmd: List[str]) -> "subprocess.CompletedProcess":
    return subprocess.run(cmd, capture_output=True, text=True)


def keychain_available() -> bool:
    return sys.platform == "darwin" and shutil.which("security") is not None


def store_in_keychain(account: str, password: str, runner: Runner = _run,
                      service: str = DEFAULT_KEYCHAIN_SERVICE) -> bool:
    proc = runner(["security", "add-generic-password", "-U", "-s", service,
                   "-a", account, "-w", password])
    return proc.returncode == 0


def render_config(username: str, from_addresses: List[str], timezone: str,
                  password_in_file: Optional[str] = None, extra: Optional[dict] = None) -> str:
    lines = [
        "# Written by `icloud-for-agents setup`. Keep this file private (chmod 600).",
        "ICLOUD_USERNAME=%s" % username,
        "FROM_ADDRESSES=%s" % ",".join(from_addresses),
        "DEFAULT_TIMEZONE=%s" % timezone,
    ]
    for key, value in (extra or {}).items():
        lines.append("%s=%s" % (key, value))
    if password_in_file:
        lines.append("ICLOUD_APP_PASSWORD=%s" % password_in_file)
    return "\n".join(lines) + "\n"


def write_config(path: Path, text: str) -> None:
    write_private_file(path, text)


def resolve_timezone(value: str) -> Optional[str]:
    """Return a valid IANA zone for `value` ("Asia/Seoul", "seoul", "shanghai"), or None."""
    value = value.strip()
    if not value:
        return None
    try:
        from zoneinfo import ZoneInfo, available_timezones
    except ImportError:  # pragma: no cover
        return value
    try:
        ZoneInfo(value)
        return value
    except Exception:
        pass
    key = value.lower().replace(" ", "_")
    matches = sorted(z for z in available_timezones()
                     if z.lower() == key or z.lower().endswith("/" + key))
    return matches[0] if len(matches) == 1 else None


def _ask(input_fn: Callable[[str], str], prompt: str, default: str = "") -> str:
    shown = "%s [%s]: " % (prompt, default) if default else "%s: " % prompt
    try:
        value = input_fn(shown).strip()
    except (EOFError, StopIteration):
        value = ""
    return value or default


def _yes_no(input_fn: Callable[[str], str], prompt: str, default: bool) -> bool:
    shown = "%s [%s] " % (prompt, "Y/n" if default else "y/N")
    while True:
        try:
            value = input_fn(shown).strip().lower()
        except (EOFError, StopIteration):
            return default
        if not value:
            return default
        if value in ("y", "yes"):
            return True
        if value in ("n", "no"):
            return False


def run_setup(stdout: TextIO = sys.stdout,
              input_fn: Callable[[str], str] = input,
              password_fn: Callable[[str], str] = getpass.getpass,
              runner: Runner = _run,
              use_keychain: Optional[bool] = None,
              test_login: Optional[Callable[[], Optional[str]]] = None,
              path: Optional[Path] = None,
              platform: Optional[str] = None,
              remote_ops=None,
              port: int = DEFAULT_HTTP_PORT) -> int:
    path = path or config_path()
    platform = platform or sys.platform
    is_mac = platform == "darwin"
    w = stdout.write
    w("\niCloud for Agents setup\n")
    w("Make an app-specific password first: account.apple.com > Sign-In and Security\n"
      "> App-Specific Passwords. Do NOT use your normal Apple ID password.\n\n")

    while True:
        username = _ask(input_fn, "Apple ID (your @icloud.com address)")
        if EMAIL_RE.match(username):
            break
        w("  That does not look like an email address. Try again.\n")

    while True:
        password = password_fn("App-specific password (hidden, xxxx-xxxx-xxxx-xxxx): ").strip()
        if APP_PW_RE.match(password.lower()):
            break
        w("  App-specific passwords look like abcd-efgh-ijkl-mnop. Try again.\n")

    raw_from = _ask(input_fn, "Send-from addresses, comma-separated (custom domain)", username)
    from_addresses = [a.strip() for a in raw_from.split(",") if a.strip()]
    bad = [a for a in from_addresses if not EMAIL_RE.match(a)]
    if bad:
        w("  Ignoring invalid addresses: %s\n" % ", ".join(bad))
        from_addresses = [a for a in from_addresses if a not in bad] or [username]

    while True:
        timezone = resolve_timezone(_ask(input_fn, "Time zone (IANA, e.g. Asia/Seoul)", "Asia/Seoul"))
        if timezone:
            break
        w("  Unknown time zone. Use a name like Asia/Seoul or Asia/Shanghai.\n")

    if use_keychain is None:
        use_keychain = keychain_available()
    in_file = None
    if use_keychain and store_in_keychain(username, password, runner):
        w("Saved the password to the macOS Keychain (service %s).\n" % DEFAULT_KEYCHAIN_SERVICE)
    else:
        in_file = password
        w("No Keychain available: the password is stored in %s (mode 600).\n" % path)

    extra = {}
    # Keep settings the wizard does not manage (allowlist, token on Linux, ...).
    managed = {"ICLOUD_USERNAME", "FROM_ADDRESSES", "DEFAULT_TIMEZONE", "ICLOUD_APP_PASSWORD",
               "ICLOUD_REMINDERS_BACKEND", "ICLOUD_NOTES_BACKEND", "ALLOW_AGENT_SEND"}
    try:
        from .config import load_file_values
        old_values = load_file_values(path) if path.exists() else {}
    except Exception:
        old_values = {}
    for key, value in old_values.items():
        if key not in managed:
            extra[key] = value
    if is_mac:
        # Full Reminders through the local app (JXA). Notes stays off: notes often hold
        # passwords and account details. Opt in by setting ICLOUD_NOTES_BACKEND=applescript.
        extra.update({"ICLOUD_REMINDERS_BACKEND": "eventkit",
                      "ICLOUD_NOTES_BACKEND": old_values.get("ICLOUD_NOTES_BACKEND", "none")})
    write_config(path, render_config(username, from_addresses, timezone, in_file, extra))
    w("Wrote %s\n" % path)

    tester = test_login or _default_login_test(path)
    w("Testing the iCloud Mail login...\n")
    error = tester()
    if error:
        w("Login failed: %s\nRun `icloud-for-agents setup` again to fix it.\n" % error)
        return 1
    w("Login OK (time zone %s). Try: python3 -m icloud_for_agents search --limit 5" % timezone + "\n")
    return setup_remote(path, stdout, input_fn, is_mac, remote_ops, port)


def setup_remote(path: Path, stdout: TextIO, input_fn: Callable[[str], str], is_mac: bool,
                 remote_ops=None, port: int = DEFAULT_HTTP_PORT) -> int:
    """Remote access for hosted assistants and the agent-send choice."""
    w = stdout.write
    w("\n")
    allow_send = _yes_no(input_fn, "Let your assistant send mail after it asks you in chat?", False)
    update_config_file(path, {"ALLOW_AGENT_SEND": "true" if allow_send else "false"})
    if allow_send:
        w("  Agent send is ON. The assistant must show you each draft and get your yes in chat.\n"
          "  Limits: MAX_RECIPIENTS=5, MAX_SENDS_PER_HOUR=10; every send is logged to audit.jsonl.\n")
    else:
        w("  Agent send is OFF. You send drafts yourself: python3 -m icloud_for_agents approve\n")

    if not _yes_no(input_fn, "Enable remote access for AI assistants (HTTP)?", is_mac):
        w("Remote access not enabled. Run `python3 -m icloud_for_agents setup` again any time.\n")
        return 0

    if remote_ops is None:
        from .service import RemoteOps
        remote_ops = RemoteOps()
    from .service import credentials_box, generate_token

    token = remote_ops.existing_token(path)
    if token:
        w("Using the existing HTTP token.\n")
    else:
        token = generate_token()
        where = remote_ops.store_token(token, path)
        w("Created an HTTP token and saved it to %s.\n" % where)

    if not is_mac:
        w("\nStart the server:  python3 -m icloud_for_agents serve --http\n"
          "It listens on 127.0.0.1:%d. Put HTTPS in front of it (Cloudflare Tunnel, Caddy or\n"
          "nginx), or use the Docker image / systemd unit described in the README.\n" % port)
        w("\n" + credentials_box(None, token) + "\n")
        return 0

    chooser = getattr(remote_ops, "pick_port", None)
    if chooser is not None:
        chosen = chooser(port)
        if chosen != port:
            w("Port %d is used by another app; using port %d instead.\n" % (port, chosen))
            port = chosen
        update_config_file(path, {"MCP_HTTP_PORT": str(port)})
    try:
        plist = remote_ops.install_server(port)
        w("Installed and started the background service: %s\n" % plist)
    except Exception as exc:
        w("Could not install the background service: %s\n"
          "Run it by hand instead: python3 -m icloud_for_agents serve --http\n" % exc)
        w("\n" + credentials_box(None, token) + "\n")
        return 1
    if remote_ops.wait_health(port):
        w("Server is running on http://127.0.0.1:%d/mcp\n" % port)
    else:
        w("The server did not answer yet; check ~/.icloud-for-agents/logs/server.log\n")

    url = None
    cloudflared = remote_ops.find_cloudflared()
    if not cloudflared:
        w("\ncloudflared is not installed, so there is no public URL yet. Install it with:\n"
          "    brew install cloudflared\n"
          "then run `python3 -m icloud_for_agents setup` again.\n")
    elif _yes_no(input_fn, "Start a free Cloudflare quick tunnel so your assistant can reach "
                           "this Mac?", True):
        try:
            remote_ops.install_tunnel(cloudflared, port)
            w("Started the tunnel service. Waiting for its public URL...\n")
            base = remote_ops.wait_tunnel_url()
            if base:
                url = base + "/mcp"
            else:
                w("No tunnel URL yet. Check in a minute with: python3 -m icloud_for_agents url\n")
        except Exception as exc:
            w("Could not start the tunnel: %s\n" % exc)
        if url:
            w("Note: quick-tunnel URLs change when the tunnel restarts (reboot, network change).\n"
              "Print the current one any time with: python3 -m icloud_for_agents url\n"
              "For a permanent URL use a named tunnel on your own domain (see README).\n")
    w("Keep this Mac awake and logged in: System Settings > Energy > Prevent automatic sleeping.\n")
    w("\n" + credentials_box(url, token) + "\n")
    return 0


def _default_login_test(path: Path) -> Callable[[], Optional[str]]:
    def test() -> Optional[str]:
        from .config import get_app_password
        from .mail import ImapMailbox
        from . import sanitize
        try:
            cfg = load_config(path)
            mb = ImapMailbox(cfg, get_app_password(cfg))
            mb.connect()
            mb.close()
            return None
        except Exception as exc:  # report, never crash the wizard
            return sanitize.scrub(str(exc))
    return test
