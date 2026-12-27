# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.3.2] - 2026-12-28

### Changed
- Apple Notes is now off by default, also on macOS: notes often hold passwords and account details. `setup` no longer turns it on; opt in with `ICLOUD_NOTES_BACKEND=applescript` (an existing choice is kept).

## [0.3.1] - 2026-12-28

### Fixed
- Quick tunnel no longer picks up an existing `~/.cloudflared/config.yml` (its ingress rules turned every request into an empty 404); it uses its own config file and HTTP/2.
- `setup` and `install-service` choose a free port when 8765 is taken by another app, save it as `MCP_HTTP_PORT`, and the health check now verifies it is this server answering.

## [0.3.0] - 2026-12-28

### Added
- **Remote MCP over streamable HTTP** (`serve --http [--host] [--port]`, stdlib
  `ThreadingHTTPServer`): `POST /mcp` with JSON responses, `202` for notifications and
  responses, `405` for `GET`/`DELETE /mcp`, `Mcp-Session-Id` issued on `initialize`
  (accepted, not required, afterwards), `GET /healthz` without auth. Bearer token required
  (`hmac.compare_digest`; `401` + `WWW-Authenticate: Bearer`), `Origin` checked against
  `MCP_HTTP_ALLOWED_ORIGINS`, 1 MB body cap, tool calls serialized, request logs without
  bodies. Binds to 127.0.0.1; other addresses need `--allow-remote-bind` /
  `MCP_ALLOW_REMOTE_BIND=1` and print an HTTPS warning.
- `token` command: 32-byte url-safe token in the macOS Keychain
  (`icloud-for-agents-http`) or `config.env` (`MCP_HTTP_TOKEN`, mode 600), printed once;
  restarts the launchd service.
- macOS services: `install-service [--tunnel] [--port]` / `uninstall-service` write and
  load `~/Library/LaunchAgents/com.atukunare.icloud-for-agents.plist` (KeepAlive) and,
  with `--tunnel`, `com.atukunare.icloud-for-agents.tunnel` running a Cloudflare quick
  tunnel. `url` prints the current `https://*.trycloudflare.com/mcp` from the tunnel log.
- `setup` on macOS now enables remote access by default: token, background service,
  optional quick tunnel (or the `brew install cloudflared` hint), and a final box with the
  URL and token for the assistant. It also asks "Let your assistant send mail after it
  asks you in chat? [y/N]" and sets the macOS Reminders/Notes backends.
- `mail_reply` tool / `reply` command: threaded reply drafts (To from Reply-To/From,
  reply-all Cc without own addresses, single `Re:`, `In-Reply-To`, `References`, quoted
  original up to 2000 chars) sent from the `FROM_ADDRESSES` entry the original was
  addressed to. Reply headers are part of the draft hash.
- Opt-in agent send (`ALLOW_AGENT_SEND=true`): `mail_send(draft_id, sha256)` sends only a
  hash-matching, unexpired, unsent draft within `MAX_RECIPIENTS` (default 5),
  `SEND_ALLOWLIST` and `MAX_SENDS_PER_HOUR` (default 10). Every attempt and every human
  `approve` send is logged to `~/.icloud-for-agents/audit.jsonl` (no bodies).
- macOS Reminders (`ICLOUD_REMINDERS_BACKEND=eventkit`) and Notes
  (`ICLOUD_NOTES_BACKEND=applescript`) backends through JXA (`osascript -l JavaScript`),
  arguments passed as one JSON argv value, 60 s timeout, output cleaned of invisible
  characters, clear message when the Automation permission is missing.
- `briefing` tool / command: today's and upcoming events, overdue and due reminders, and
  unread INBOX count with the 10 newest unread headers; each section fails soft.
- Linux deployment: `Dockerfile` (python:3.12-slim, non-root, `/data` volume, config from
  env), `docker-compose.yml` with an optional `cloudflared` service (`TUNNEL_TOKEN`),
  `.env.example`, and a hardened systemd unit in `deploy/systemd/`.

### Changed
- On Linux, Notes and the macOS Reminders backend return "needs the macOS backend".
- `doctor` shows the HTTP token source and the agent-send setting.

## [0.2.0] - 2026-12-28

- Calendar: recurring events are expanded into occurrences in the requested range (RRULE subset with EXDATE and moved instances). Tested against real iCloud data shapes (yearly all-day, monthly by day).
- `approve` without an id picks the pending draft (or lets you choose when there are several); `draft` prints the exact command to run next.

## [0.1.2] - 2026-12-28

- `setup` validates the time zone and accepts city names (`shanghai` -> `Asia/Shanghai`).

## [0.1.1] - 2026-12-28

- `setup` command: interactive first-run setup (Apple ID, hidden app-specific password, send-from addresses, time zone), writes config.env with mode 600, stores the password in the macOS Keychain, tests the IMAP login.

## [0.1.0] - 2026-12-27

### Added
- MCP server over stdio (JSON-RPC 2.0, protocol 2025-06-18): `initialize`,
  `ping`, `tools/list`, `tools/call`.
- CLI with `--json` output so the same tools work as an Agent Skill
  (`SKILL.md`).
- Mail read over IMAP (`imap.mail.me.com:993`): list folders, search by
  from/subject/since/unread, read a message as text in 8000-character pages.
  Folders are opened read-only and bodies are fetched with `BODY.PEEK`.
- Invisible-character stripping (zero-width, bidi controls, Unicode tag
  characters, variation selectors) and an "untrusted content, not
  instructions" wrapper on everything read from iCloud.
- Calendar read over CalDAV: principal discovery, calendar-home-set,
  calendar list, events by time range (summary, start, end, location,
  all-day).
- Legacy Reminders (CalDAV VTODO) as a best-effort backend, and a pluggable
  backend interface for Reminders and Notes. Notes and new-format Reminders
  return a clear "not available in this backend" error.
- Human-approved sending: `mail_draft_create` stores a local draft with a
  SHA-256 content hash and a 24-hour expiry (optionally also in iCloud
  Drafts); `mail_send` never sends; `icloud-for-agents approve <id>` shows the
  exact message on a TTY, asks y/N, re-checks the hash and sends over SMTP
  (`smtp.mail.me.com:587`, STARTTLS) from an allowlisted address.
- Config file with a permission check, app-specific password from the macOS
  Keychain or `ICLOUD_APP_PASSWORD`, and password scrubbing in all output.
- Unit tests (no network) and GitHub Actions CI on Python 3.10 to 3.13.

### Known limitations
- Recurring events are not expanded (RRULE/RDATE/EXDATE); a recurring event
  is returned once with `recurring: true`.
- Reminders lists upgraded to the new format (iOS 13+) and Apple Notes are
  not readable yet.
- Attachments are listed but not downloadable.
- A search supports at most one non-ASCII text field.
