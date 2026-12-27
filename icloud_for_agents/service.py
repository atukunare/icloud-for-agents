"""Remote access helpers: HTTP token, macOS launchd services, Cloudflare quick tunnel.

* ``token``: a 32-byte url-safe bearer token, stored in the macOS Keychain
  (service icloud-for-agents-http) or, elsewhere, in config.env (mode 600).
* ``install-service``: ~/Library/LaunchAgents/com.atukunare.icloud-for-agents.plist
  running ``serve --http`` with KeepAlive, loaded with ``launchctl bootstrap``.
  ``--tunnel`` adds com.atukunare.icloud-for-agents.tunnel running
  ``cloudflared tunnel --url http://127.0.0.1:<port>`` (a free quick tunnel).
* ``url``: the current https://<name>.trycloudflare.com/mcp URL, read from the
  tunnel log. Quick-tunnel URLs change whenever cloudflared restarts.
"""

from __future__ import annotations

import os
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Callable, List, Optional

from . import config as config_mod
from .config import (DEFAULT_HTTP_PORT, HTTP_KEYCHAIN_ACCOUNT, HTTP_KEYCHAIN_SERVICE,
                     update_config_file)

LABEL = "com.atukunare.icloud-for-agents"
TUNNEL_LABEL = LABEL + ".tunnel"
CLOUDFLARED_CANDIDATES = ("/opt/homebrew/bin/cloudflared", "/usr/local/bin/cloudflared")
TRYCLOUDFLARE_RE = re.compile(r"https://[a-z0-9][a-z0-9-]*\.trycloudflare\.com")
SERVICE_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

Runner = Callable[[List[str]], "subprocess.CompletedProcess"]


class ServiceError(Exception):
    pass


def _run(cmd: List[str]) -> "subprocess.CompletedProcess":
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60)


# ---------------------------------------------------------------- token
def generate_token() -> str:
    return secrets.token_urlsafe(32)


def keychain_available(platform: Optional[str] = None) -> bool:
    return (platform or sys.platform) == "darwin" and shutil.which("security") is not None


def store_token(token: str, path: Optional[Path] = None, platform: Optional[str] = None,
                runner: Runner = _run, use_keychain: Optional[bool] = None) -> str:
    """Store the HTTP token. Returns a human description of where it went."""
    path = path or config_mod.config_path()
    if use_keychain is None:
        use_keychain = keychain_available(platform)
    if use_keychain:
        proc = runner(["security", "add-generic-password", "-U", "-s", HTTP_KEYCHAIN_SERVICE,
                       "-a", HTTP_KEYCHAIN_ACCOUNT, "-w", token])
        if proc.returncode == 0:
            if path.exists() and "MCP_HTTP_TOKEN" in config_mod.load_file_values(path):
                update_config_file(path, {"MCP_HTTP_TOKEN": None})  # Keychain wins from now on
            return "macOS Keychain (service %s)" % HTTP_KEYCHAIN_SERVICE
    update_config_file(path, {"MCP_HTTP_TOKEN": token})
    return "%s (MCP_HTTP_TOKEN, mode 600)" % path


# --------------------------------------------------------------- launchd
def launch_agents_dir() -> Path:
    return Path("~/Library/LaunchAgents").expanduser()


def logs_dir() -> Path:
    return config_mod.home_dir() / "logs"


def plist_path(label: str = LABEL, directory: Optional[Path] = None) -> Path:
    return (directory or launch_agents_dir()) / ("%s.plist" % label)


def tunnel_log_path() -> Path:
    return logs_dir() / "tunnel.log"


def package_root() -> str:
    return str(Path(__file__).resolve().parent.parent)


def server_plist(port: int = DEFAULT_HTTP_PORT, python: Optional[str] = None,
                 log_dir: Optional[Path] = None) -> dict:
    log_dir = log_dir or logs_dir()
    env = {"PATH": SERVICE_PATH, "PYTHONPATH": package_root(), "PYTHONUNBUFFERED": "1"}
    if os.environ.get("ICLOUD_FOR_AGENTS_HOME"):
        env["ICLOUD_FOR_AGENTS_HOME"] = os.environ["ICLOUD_FOR_AGENTS_HOME"]
    return {
        "Label": LABEL,
        "ProgramArguments": [python or sys.executable, "-m", "icloud_for_agents", "serve",
                             "--http", "--host", "127.0.0.1", "--port", str(int(port))],
        "EnvironmentVariables": env,
        "WorkingDirectory": str(Path.home()),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "ProcessType": "Background",
        "StandardOutPath": str(log_dir / "server.log"),
        "StandardErrorPath": str(log_dir / "server.log"),
    }


def quick_tunnel_config_path() -> Path:
    return config_mod.home_dir() / "cloudflared-quick.yml"


def write_quick_tunnel_config(path: Optional[Path] = None) -> Path:
    """An almost empty cloudflared config.

    Without --config, cloudflared reads ~/.cloudflared/config.yml. If the user already has a
    named tunnel there, its ingress rules (usually ending in http_status:404) take over the
    quick tunnel and every request gets an empty 404. Pointing at our own file avoids that.
    """
    path = path or quick_tunnel_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Used by icloud-for-agents for its Cloudflare quick tunnel.\n"
                    "no-autoupdate: true\n", encoding="utf-8")
    return path


def tunnel_plist(cloudflared: str, port: int = DEFAULT_HTTP_PORT,
                 log_dir: Optional[Path] = None, config_file: Optional[Path] = None) -> dict:
    log_dir = log_dir or logs_dir()
    config_file = config_file or quick_tunnel_config_path()
    return {
        "Label": TUNNEL_LABEL,
        # http2: QUIC (UDP 7844) is often blocked or flaky on home networks.
        "ProgramArguments": [cloudflared, "tunnel", "--config", str(config_file),
                             "--protocol", "http2", "--no-autoupdate", "--url",
                             "http://127.0.0.1:%d" % int(port)],
        "EnvironmentVariables": {"PATH": SERVICE_PATH},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "ProcessType": "Background",
        "StandardOutPath": str(log_dir / "tunnel.log"),
        "StandardErrorPath": str(log_dir / "tunnel.log"),
    }


def _require_mac(platform: Optional[str]) -> None:
    if (platform or sys.platform) != "darwin":
        raise ServiceError("install-service is for macOS (launchd). On Linux use the systemd unit "
                           "in deploy/systemd/ or the Docker image (see README).")


def _domain() -> str:
    return "gui/%d" % os.getuid()


def load_plist(data: dict, directory: Optional[Path] = None, runner: Runner = _run,
               platform: Optional[str] = None) -> Path:
    _require_mac(platform)
    path = plist_path(data["Label"], directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    for key in ("StandardOutPath", "StandardErrorPath"):
        Path(data[key]).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        plistlib.dump(data, fh)
    os.chmod(path, 0o644)
    runner(["launchctl", "bootout", "%s/%s" % (_domain(), data["Label"])])  # ignore "not loaded"
    proc = runner(["launchctl", "bootstrap", _domain(), str(path)])
    if proc.returncode != 0:
        raise ServiceError("launchctl bootstrap failed: %s" % ((proc.stderr or "").strip()
                                                               or proc.returncode))
    return path


def install_server_service(port: int = DEFAULT_HTTP_PORT, directory: Optional[Path] = None,
                           runner: Runner = _run, platform: Optional[str] = None) -> Path:
    return load_plist(server_plist(port), directory, runner, platform)


def install_tunnel_service(cloudflared: str, port: int = DEFAULT_HTTP_PORT,
                           directory: Optional[Path] = None, runner: Runner = _run,
                           platform: Optional[str] = None) -> Path:
    _require_mac(platform)
    log = tunnel_log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("")  # start fresh so the URL we read is the new one
    cfg = write_quick_tunnel_config()
    return load_plist(tunnel_plist(cloudflared, port, config_file=cfg), directory, runner, platform)


def uninstall_services(directory: Optional[Path] = None, runner: Runner = _run,
                       platform: Optional[str] = None) -> List[Path]:
    _require_mac(platform)
    removed = []
    for label in (TUNNEL_LABEL, LABEL):
        path = plist_path(label, directory)
        runner(["launchctl", "bootout", "%s/%s" % (_domain(), label)])
        if path.exists():
            path.unlink()
            removed.append(path)
    return removed


def restart_server_service(runner: Runner = _run, platform: Optional[str] = None,
                           directory: Optional[Path] = None) -> bool:
    if (platform or sys.platform) != "darwin" or not plist_path(LABEL, directory).exists():
        return False
    return runner(["launchctl", "kickstart", "-k", "%s/%s" % (_domain(), LABEL)]).returncode == 0


# ------------------------------------------------------------ cloudflared
def find_cloudflared(which: Callable[[str], Optional[str]] = shutil.which,
                     exists: Callable[[str], bool] = os.path.exists) -> Optional[str]:
    found = which("cloudflared")
    if found:
        return found
    for cand in CLOUDFLARED_CANDIDATES:
        if exists(cand):
            return cand
    return None


def read_tunnel_url(path: Optional[Path] = None) -> Optional[str]:
    path = path or tunnel_log_path()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    hits = [h for h in TRYCLOUDFLARE_RE.findall(text) if h != "https://api.trycloudflare.com"]
    return hits[-1] if hits else None


def wait_for_tunnel_url(path: Optional[Path] = None, timeout: float = 45.0,
                        sleep: Callable[[float], None] = time.sleep) -> Optional[str]:
    waited = 0.0
    while True:
        url = read_tunnel_url(path)
        if url or waited >= timeout:
            return url
        sleep(1.0)
        waited += 1.0


def port_is_free(port: int, host: str = "127.0.0.1") -> bool:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, int(port)))
            return True
        except OSError:
            return False


def is_our_server(port: int) -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=2) as r:
            return r.status == 200 and r.read(16).strip() == b"ok"
    except Exception:
        return False


def pick_port(preferred: int = DEFAULT_HTTP_PORT, span: int = 40,
              free: Callable[[int], bool] = port_is_free,
              ours: Callable[[int], bool] = is_our_server) -> int:
    """`preferred` if free or already ours, else the next free port above it."""
    for port in range(int(preferred), int(preferred) + span):
        if free(port) or ours(port):
            return port
    raise RuntimeError("no free port between %d and %d" % (preferred, preferred + span - 1))


def wait_for_health(port: int = DEFAULT_HTTP_PORT, timeout: float = 15.0,
                    sleep: Callable[[float], None] = time.sleep) -> bool:
    waited = 0.0
    while True:
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=2) as r:
                if r.status == 200 and r.read(16).strip() == b"ok":
                    return True
        except Exception:
            pass
        if waited >= timeout:
            return False
        sleep(1.0)
        waited += 1.0


def credentials_box(url: Optional[str], token: str) -> str:
    """The two values the owner gives to the hosted assistant."""
    url_line = url or "(no public URL yet - see the steps above)"
    rows = ["Give these two values to your assistant", "",
            "Server URL:  %s" % url_line, "Token:       %s" % token, "",
            "Transport: streamable HTTP. Header: Authorization: Bearer <token>",
            "The token is shown only now. Lost it? Run: python3 -m icloud_for_agents token"]
    width = max(len(r) for r in rows) + 2
    line = "+" + "-" * (width + 2) + "+"
    body = ["| " + r.ljust(width) + " |" for r in rows]
    return "\n".join([line] + body + [line])


class RemoteOps:
    """Everything setup needs for remote access, bundled so tests can fake it."""

    def __init__(self, platform: Optional[str] = None, runner: Runner = _run) -> None:
        self.platform = platform or sys.platform
        self.runner = runner

    def existing_token(self, path: Path) -> Optional[str]:
        try:
            cfg = config_mod.load_config(path)
        except Exception:
            return None
        return config_mod.get_http_token(cfg)

    def store_token(self, token: str, path: Path) -> str:
        return store_token(token, path=path, platform=self.platform, runner=self.runner)

    def pick_port(self, preferred: int) -> int:
        return pick_port(preferred)

    def install_server(self, port: int) -> Path:
        return install_server_service(port, runner=self.runner, platform=self.platform)

    def wait_health(self, port: int) -> bool:
        return wait_for_health(port)

    def find_cloudflared(self) -> Optional[str]:
        return find_cloudflared()

    def install_tunnel(self, cloudflared: str, port: int) -> Path:
        return install_tunnel_service(cloudflared, port, runner=self.runner, platform=self.platform)

    def wait_tunnel_url(self) -> Optional[str]:
        return wait_for_tunnel_url()

    def restart_server(self) -> bool:
        return restart_server_service(runner=self.runner, platform=self.platform)
