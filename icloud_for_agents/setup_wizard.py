"""Interactive first-run setup: `icloud-for-agents setup`.

Asks for the Apple ID and the app-specific password, writes
~/.icloud-for-agents/config.env (mode 600), stores the password in the macOS
Keychain when available (otherwise in config.env), and tests the IMAP login.
The password is read with getpass, so it is never echoed or printed.
"""

from __future__ import annotations

import getpass
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional, TextIO

from .config import DEFAULT_KEYCHAIN_SERVICE, config_path, load_config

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
                  password_in_file: Optional[str] = None) -> str:
    lines = [
        "# Written by `icloud-for-agents setup`. Keep this file private (chmod 600).",
        "ICLOUD_USERNAME=%s" % username,
        "FROM_ADDRESSES=%s" % ",".join(from_addresses),
        "DEFAULT_TIMEZONE=%s" % timezone,
    ]
    if password_in_file:
        lines.append("ICLOUD_APP_PASSWORD=%s" % password_in_file)
    return "\n".join(lines) + "\n"


def write_config(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.chmod(path, 0o600)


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
    value = input_fn(shown).strip()
    return value or default


def run_setup(stdout: TextIO = sys.stdout,
              input_fn: Callable[[str], str] = input,
              password_fn: Callable[[str], str] = getpass.getpass,
              runner: Runner = _run,
              use_keychain: Optional[bool] = None,
              test_login: Optional[Callable[[], Optional[str]]] = None,
              path: Optional[Path] = None) -> int:
    path = path or config_path()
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

    write_config(path, render_config(username, from_addresses, timezone, in_file))
    w("Wrote %s\n" % path)

    tester = test_login or _default_login_test(path)
    w("Testing the iCloud Mail login...\n")
    error = tester()
    if error:
        w("Login failed: %s\nRun `icloud-for-agents setup` again to fix it.\n" % error)
        return 1
    w("Login OK (time zone %s). Try: python3 -m icloud_for_agents search --limit 5" % timezone + "\n")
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
