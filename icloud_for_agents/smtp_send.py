"""SMTP submission to iCloud. Called only from the human `approve` command."""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from typing import List

from . import sanitize
from .config import Config


class SendError(Exception):
    pass


def send_message(cfg: Config, password: str, msg: EmailMessage, envelope_from: str,
                 recipients: List[str], smtp_factory=None) -> str:
    """Send via smtp.mail.me.com:587 with STARTTLS. Returns the Message-ID."""
    factory = smtp_factory or (lambda host, port: smtplib.SMTP(host, port, timeout=60))
    try:
        server = factory(cfg.smtp_host, cfg.smtp_port)
        try:
            server.ehlo()
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
            server.login(cfg.smtp_login(), password)
            refused = server.send_message(msg, from_addr=envelope_from, to_addrs=recipients)
        finally:
            try:
                server.quit()
            except Exception:
                pass
    except smtplib.SMTPAuthenticationError:
        raise SendError("SMTP login failed for %s; check the app-specific password" % cfg.smtp_login())
    except (smtplib.SMTPException, OSError) as exc:
        raise SendError("SMTP send failed: %s" % sanitize.scrub(str(exc)))
    if refused:
        raise SendError("some recipients were refused: %s" % ", ".join(sorted(refused)))
    return str(msg["Message-ID"])
