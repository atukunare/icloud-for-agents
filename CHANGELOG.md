# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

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
