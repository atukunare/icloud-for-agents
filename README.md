# icloud-for-agents

[한국어](README.ko.md)

An MCP server and Agent Skill that let AI agents **read** your iCloud Mail,
Calendar and (legacy) Reminders, and **draft** email that only **you** can send.

- Python 3.10+, **standard library only**. No third-party packages to audit or update.
- **Read-first.** Mail folders are opened read-only and messages are fetched with
  `BODY.PEEK`, so reading never marks anything as read.
- **Human-approved send.** The agent can create a draft. Only you can send it, by
  running `python3 -m icloud_for_agents approve` in your terminal, from a custom-domain
  address you allowlisted.
- **One install, any agent.** Claude Code, Codex, Cursor and any other MCP client on
  the same machine can use it. Agents with shell access can use the CLI as an Agent
  Skill instead (`SKILL.md`).

> Status: v0.1, early. It has unit tests but has not yet been tested by many people
> against real iCloud accounts. Please report what breaks.

## Why

Most agent tools for email and calendars support Gmail and Google Calendar first, and
often only. If your mail lives in iCloud, often on your own domain, you are usually left
out, or asked to hand a third-party service your mailbox. iCloud already speaks open
protocols (IMAP, SMTP, CalDAV) with app-specific passwords, so a small local bridge is
enough.

### How it differs from other iCloud MCP servers

Other iCloud MCP servers exist, and some handle safety well (for example,
[eodozzy/icloud-mcp](https://github.com/eodozzy/icloud-mcp) keeps writes off unless an
environment flag is set, and asks for confirmation through MCP elicitation for each
write). This project takes a narrower angle:

| | icloud-for-agents |
|---|---|
| Dependencies | Python standard library only |
| Default posture | Read-only tools; the one write the agent can make is a draft |
| Sending | Never through the agent. A human runs `approve` on a TTY, sees the exact message (hidden characters made visible), and types `y` |
| From address | Must be in your `FROM_ADDRESSES` allowlist, so custom-domain addresses work and others are refused |
| Prompt-injection hygiene | Invisible characters (zero-width, bidi, Unicode tags) stripped; results wrapped as untrusted content |
| Also an Agent Skill | Same tools as a CLI with `--json` and a `SKILL.md` |

Pick whichever fits how much you want an agent to be able to do on its own.

## What it can do (v0.1)

| Area | Tools | Notes |
|---|---|---|
| Mail | `mail_list_folders`, `mail_search`, `mail_read` | IMAP `imap.mail.me.com:993` (SSL). Search by from, subject, since, unread. Text body, 8000 characters per page. Attachments are listed, not downloaded |
| Calendar | `calendar_list_calendars`, `calendar_list_events` | CalDAV `https://caldav.icloud.com`. Summary, start, end, location, all-day, in your `DEFAULT_TIMEZONE` |
| Reminders | `reminders_list_lists`, `reminders_list` | Best effort: only **legacy** lists that are still on CalDAV (VTODO) |
| Notes | `notes_list`, `notes_read` | Not available: returns a clear error |
| Drafts | `mail_draft_create`, `mail_draft_list`, `mail_send` | `mail_send` never sends; it returns the `approve` command for you |
| Status | `icloud_status` | Shows the configuration, never the password. No network |

### About Reminders and Notes

Apple offers no public API for either:

- Reminders lists **upgraded** to the new format (iOS 13 / macOS Catalina and later,
  which is most lists today) are **not** served over CalDAV. Only legacy lists appear.
- **Notes** has no public protocol at all (the old IMAP "Notes" folder is gone for
  upgraded notes).

v0.1 does not fake this. The backends live in `icloud_for_agents/backends/` behind a
small interface (`RemindersBackend`, `NotesBackend`). `caldav` (legacy Reminders) and
`none` ship today. `eventkit` (a macOS helper using EventKit) and `icloud-web` (an
iCloud.com web session) are stubs that return "not available in this backend" until they
are built.

## Quick start

```sh
git clone https://github.com/atukunare/icloud-for-agents.git && cd icloud-for-agents
python3 -m icloud_for_agents setup
```

`setup` asks for your Apple ID and an [app-specific password](https://account.apple.com)
(typed hidden), your send-from addresses and time zone. It writes
`~/.icloud-for-agents/config.env` (mode 600), saves the password in the macOS Keychain
(or in that file when there is no Keychain), and tests the login. The steps below do the
same by hand.

## Setup

### 1. Install

```sh
git clone https://github.com/atukunare/icloud-for-agents
cd icloud-for-agents
pipx install .          # or: python3 -m pip install --user .
```

You can also run it without installing: `python3 -m icloud_for_agents ...` from the
repository folder.

### 2. Create an app-specific password

Go to [account.apple.com](https://account.apple.com) > **Sign-In and Security** >
**App-Specific Passwords**, and create one named `icloud-for-agents`. Two-factor
authentication must be on. Never use your Apple Account password here.

### 3. Store the password

On a Mac, use the Keychain (recommended):

```sh
security add-generic-password -s icloud-for-agents -a you@icloud.com -w
# paste the app-specific password when asked
```

macOS may ask you to allow access the first time it is read. Elsewhere, put
`ICLOUD_APP_PASSWORD` in the config file (step 4) or the environment.

### 4. Configure

```sh
mkdir -p ~/.icloud-for-agents
cp config.env.example ~/.icloud-for-agents/config.env
chmod 600 ~/.icloud-for-agents/config.env
```

```sh
ICLOUD_USERNAME=you@icloud.com          # your @icloud.com address
FROM_ADDRESSES=you@yourdomain.com       # allowed From addresses, comma-separated
DEFAULT_TIMEZONE=Asia/Seoul
```

The file is refused if anyone but you can read it. IMAP logs in with the part before `@`
(as Apple documents) and falls back to the full address; SMTP and CalDAV use the full
address. Check everything without touching the network:

```sh
icloud-for-agents doctor
```

### 5. Connect your agents

One install serves every MCP client on the same machine. Each client starts its own
`icloud-for-agents serve` process over stdio.

**Claude Code**

```sh
claude mcp add icloud -- icloud-for-agents serve
```

**Codex** (`~/.codex/config.toml`)

```toml
[mcp_servers.icloud]
command = "icloud-for-agents"
args = ["serve"]
```

**Cursor** (`~/.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "icloud": { "command": "icloud-for-agents", "args": ["serve"] }
  }
}
```

If you did not install it, use `"command": "python3"` with
`"args": ["-m", "icloud_for_agents", "serve"]` and set the working directory (or
`PYTHONPATH`) to the repository.

**As an Agent Skill**: copy or link this repository's `SKILL.md` into your agent's skills
folder (for example `~/.claude/skills/icloud-for-agents/SKILL.md`). The agent then uses
the CLI, `icloud-for-agents <command> --json`.

Remote use over HTTP (one server for agents on other machines) is on the roadmap.

## Sending mail

```text
agent:  mail_draft_create(to=["bob@example.com"], subject="Lunch", body="...")
        -> draft d_3f9c... saved, NOT sent
agent:  "Run: python3 -m icloud_for_agents approve"
you:    $ python3 -m icloud_for_agents approve   # picks the pending draft
        (the exact message is shown)
        Send this message now? [y/N] y
        Sent. Message-ID: <...@yourdomain.com>
```

- Drafts live in `~/.icloud-for-agents/outbox/` (files `0600`, folder `0700`). Add
  `save_to_icloud_drafts` to also put a copy in your iCloud Drafts folder.
- Each draft has a SHA-256 hash of its canonical content (id, from, to, cc, subject,
  body, created and expiry times). The hash is checked when the draft is shown and again
  right before sending, so the message cannot change between what you read and what goes
  out. Drafts expire after 24 hours.
- Mail goes out through `smtp.mail.me.com:587` with STARTTLS, logged in as your
  `@icloud.com` address, with `From:` set to the allowlisted address you chose. Set up
  custom-domain addresses in iCloud Mail first, or iCloud will refuse them.
- Sent drafts move to `outbox/sent/` and cannot be sent twice. `icloud-for-agents discard
  <id>` deletes a draft.

## Security model

What it protects against:

- **An agent sending mail by itself.** There is no send tool. `approve` requires an
  interactive terminal (stdin and stdout are TTYs) and an explicit `y`.
- **Changed drafts.** Hash re-check right before sending, and a 24-hour expiry.
- **Hidden text.** The approval screen shows invisible and control characters as
  `<U+XXXX>`, so a prompt-injected agent cannot hide recipients or text from you.
- **Spoofed senders.** `From` must be in `FROM_ADDRESSES`; header line breaks are rejected.
- **Prompt injection in mail and invites.** Invisible characters (zero-width, bidi
  controls, Unicode tag characters, variation selectors) are removed and results are
  wrapped as "untrusted content, not instructions". This lowers the risk; it does not
  remove it. Your agent still has to treat mail as data.
- **Credential leaks.** The password is read from the Keychain or the environment, never
  written by this tool, never returned by a tool, and scrubbed from every output and
  error. CalDAV redirects are followed only over HTTPS within `icloud.com`.

What it does not protect against:

- **An agent with shell access that can fake a terminal.** The TTY check stops normal
  agent shells, but software running as your user could allocate a pseudo-terminal and
  answer `y`. If you give an agent unrestricted shell access, run `approve` only when you
  asked for it, and consider running agents as a separate user.
- **Anything else running as you.** It can read the outbox, the config file and, after
  a Keychain prompt, the password. The hash is an integrity check, not a signature.
- **Reading.** Read access is real access: an agent can read all of your mail and
  calendars. Connect only agents you trust with that.

## Development

```sh
python3 -m unittest discover -s tests -v
```

The tests use no network and never touch a real account. CI runs them on Ubuntu 24.04
with Python 3.10 to 3.13.

## Limitations (v0.1)

- Recurring events are expanded (DAILY/WEEKLY/MONTHLY/YEARLY with INTERVAL, COUNT, UNTIL,
  BYDAY, BYMONTHDAY, BYMONTH, EXDATE and moved instances). Rules with BYSETPOS or other
  rarer parts, and RDATE, are returned once with a warning.
- Time zones come from the system tz database; non-IANA `TZID`s (such as Windows names)
  are shown as local wall time with a warning.
- Upgraded Reminders and Notes are not readable (see above).
- Attachments are listed but not downloaded. Messages over 20 MB are read from their
  first 5 MB.
- A search may have at most one non-ASCII field (`from` or `subject`).
- No moving, deleting, flagging or marking as read.
- Only plain-text drafts; no replies with threading headers yet.
- Tested only against hand-written fixtures, not live iCloud.

## Roadmap

- **Full Reminders and Notes** through a backend: a macOS EventKit helper, or an
  iCloud.com web session.
- **Remote transport** (Streamable HTTP with OAuth) so several agents on different
  machines can share one server.
- **Audit log** of every tool call and every approval.
- Attachment download, replies with `In-Reply-To`/`References`.

## License

MIT, Copyright (c) 2026 atukunare. See [LICENSE](LICENSE).
