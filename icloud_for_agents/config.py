"""Configuration and credential loading.

Configuration lives in ``~/.icloud-for-agents/config.env`` (override the
directory with ``ICLOUD_FOR_AGENTS_HOME``). Process environment variables
take precedence over the file.

The app-specific password is read from the macOS Keychain when the
``security`` tool is available, otherwise from ``ICLOUD_APP_PASSWORD``. It is
registered with :mod:`sanitize` so it is scrubbed from every output.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import sanitize

DEFAULT_IMAP_HOST = "imap.mail.me.com"
DEFAULT_IMAP_PORT = 993
DEFAULT_SMTP_HOST = "smtp.mail.me.com"
DEFAULT_SMTP_PORT = 587
DEFAULT_CALDAV_URL = "https://caldav.icloud.com"
DEFAULT_KEYCHAIN_SERVICE = "icloud-for-agents"

APPLE_MAIL_DOMAINS = ("icloud.com", "me.com", "mac.com")


class ConfigError(Exception):
    """A configuration problem the user must fix. Never contains secrets."""


def home_dir() -> Path:
    override = os.environ.get("ICLOUD_FOR_AGENTS_HOME")
    if override:
        return Path(override).expanduser()
    return Path("~/.icloud-for-agents").expanduser()


def config_path() -> Path:
    return home_dir() / "config.env"


def parse_env_text(text: str) -> Dict[str, str]:
    """Parse KEY=VALUE lines. Supports comments, ``export`` and quotes."""
    values: Dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key:
            values[key] = value
    return values


def check_permissions(path: Path) -> None:
    """Refuse a config file that group or others can read or write."""
    if os.name != "posix":
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise ConfigError(
            "%s has permissions %o; it must be readable only by you. Run: chmod 600 %s"
            % (path, mode, path)
        )


def load_file_values(path: Optional[Path] = None) -> Dict[str, str]:
    path = path or config_path()
    if not path.exists():
        return {}
    check_permissions(path)
    return parse_env_text(path.read_text(encoding="utf-8"))


def _split_list(value: str) -> List[str]:
    return [v.strip() for v in value.replace(";", ",").split(",") if v.strip()]


@dataclass
class Config:
    username: str = ""
    from_addresses: List[str] = field(default_factory=list)
    default_timezone: str = "UTC"
    imap_host: str = DEFAULT_IMAP_HOST
    imap_port: int = DEFAULT_IMAP_PORT
    smtp_host: str = DEFAULT_SMTP_HOST
    smtp_port: int = DEFAULT_SMTP_PORT
    caldav_url: str = DEFAULT_CALDAV_URL
    keychain_service: str = DEFAULT_KEYCHAIN_SERVICE
    reminders_backend: str = "caldav"
    notes_backend: str = "none"
    app_password_env: Optional[str] = None  # value from env/file, if any
    source: str = "defaults"

    # ------------------------------------------------------------ derived
    def require_username(self) -> str:
        if not self.username:
            raise ConfigError(
                "ICLOUD_USERNAME is not set. Put your @icloud.com address in %s" % config_path()
            )
        return self.username

    def imap_login_candidates(self) -> List[str]:
        """Apple: IMAP user name is the part before @; fall back to the full address."""
        user = self.require_username()
        local, at, domain = user.partition("@")
        if at and domain.lower() in APPLE_MAIL_DOMAINS and local:
            return [local, user]
        return [user]

    def smtp_login(self) -> str:
        return self.require_username()

    def allowed_from(self) -> List[str]:
        if self.from_addresses:
            return list(self.from_addresses)
        return [self.username] if self.username else []

    def is_allowed_from(self, address: str) -> bool:
        address = (address or "").strip().lower()
        return any(address == a.lower() for a in self.allowed_from())

    def public_summary(self) -> dict:
        """Safe to show: never includes the password."""
        return {
            "username": self.username or None,
            "from_addresses": self.allowed_from(),
            "default_timezone": self.default_timezone,
            "imap": "%s:%d" % (self.imap_host, self.imap_port),
            "smtp": "%s:%d (STARTTLS)" % (self.smtp_host, self.smtp_port),
            "caldav": self.caldav_url,
            "reminders_backend": self.reminders_backend,
            "notes_backend": self.notes_backend,
            "config_file": str(config_path()),
        }


def load_config(path: Optional[Path] = None, environ: Optional[Dict[str, str]] = None) -> Config:
    environ = dict(os.environ if environ is None else environ)
    file_values = load_file_values(path)
    merged = dict(file_values)
    merged.update({k: v for k, v in environ.items() if k.startswith("ICLOUD_") or k in (
        "FROM_ADDRESSES", "DEFAULT_TIMEZONE")})

    def get(key: str, default: str = "") -> str:
        return merged.get(key, default) or default

    cfg = Config(
        username=get("ICLOUD_USERNAME").strip(),
        from_addresses=_split_list(get("FROM_ADDRESSES")),
        default_timezone=get("DEFAULT_TIMEZONE", "UTC").strip(),
        imap_host=get("ICLOUD_IMAP_HOST", DEFAULT_IMAP_HOST),
        imap_port=int(get("ICLOUD_IMAP_PORT", str(DEFAULT_IMAP_PORT))),
        smtp_host=get("ICLOUD_SMTP_HOST", DEFAULT_SMTP_HOST),
        smtp_port=int(get("ICLOUD_SMTP_PORT", str(DEFAULT_SMTP_PORT))),
        caldav_url=get("ICLOUD_CALDAV_URL", DEFAULT_CALDAV_URL).rstrip("/"),
        keychain_service=get("ICLOUD_KEYCHAIN_SERVICE", DEFAULT_KEYCHAIN_SERVICE),
        reminders_backend=get("ICLOUD_REMINDERS_BACKEND", "caldav").lower(),
        notes_backend=get("ICLOUD_NOTES_BACKEND", "none").lower(),
        app_password_env=merged.get("ICLOUD_APP_PASSWORD") or None,
        source=str(path or config_path()) if file_values else "environment",
    )
    if cfg.app_password_env:
        sanitize.register_secret(cfg.app_password_env)
    return cfg


Runner = Callable[[List[str]], "subprocess.CompletedProcess"]


def _default_runner(cmd: List[str]) -> "subprocess.CompletedProcess":
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


def keychain_password(service: str, account: str, runner: Optional[Runner] = None) -> Optional[str]:
    """Read a generic password from the macOS Keychain, or None."""
    if runner is None:
        if sys.platform != "darwin" or not shutil.which("security"):
            return None
        runner = _default_runner
    try:
        proc = runner(["security", "find-generic-password", "-s", service, "-a", account, "-w"])
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    value = (proc.stdout or "").strip()
    return value or None


def get_app_password(cfg: Config, runner: Optional[Runner] = None) -> str:
    """Return the app-specific password. Raise ConfigError without leaking it."""
    account = cfg.require_username()
    password = keychain_password(cfg.keychain_service, account, runner=runner)
    if not password:
        password = cfg.app_password_env
    if not password:
        raise ConfigError(
            "No app-specific password found. Store one in the macOS Keychain "
            "(security add-generic-password -s %s -a %s -w) or set ICLOUD_APP_PASSWORD "
            "in %s. Create it at https://account.apple.com (Sign-In and Security > "
            "App-Specific Passwords)." % (cfg.keychain_service, account, config_path())
        )
    sanitize.register_secret(password)
    return password


def password_source(cfg: Config, runner: Optional[Runner] = None) -> str:
    """Where a password would come from, for `doctor`. Never the value."""
    if not cfg.username:
        return "unknown (ICLOUD_USERNAME not set)"
    if keychain_password(cfg.keychain_service, cfg.username, runner=runner):
        return "macOS Keychain (service %s)" % cfg.keychain_service
    if cfg.app_password_env:
        return "ICLOUD_APP_PASSWORD"
    return "missing"
