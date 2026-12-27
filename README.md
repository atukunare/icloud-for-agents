# icloud-for-agents

[한국어](README.ko.md)

An MCP server and Agent Skill that let AI agents **read** your iCloud Mail,
Calendar, Reminders and Notes, **reply** from your custom-domain address, and **send**
only what you approved.

- Python 3.10+, **standard library only**. No third-party packages to audit or update.
- **Read-first.** Mail folders are opened read-only and messages are fetched with
  `BODY.PEEK`, so reading never marks anything as read.
- **Approved send.** The agent creates a draft. By default only you can send it, by
  running `python3 -m icloud_for_agents approve` in your terminal. Optionally
  (`ALLOW_AGENT_SEND=true`) the agent may send a draft after you confirm it in chat,
  with hash pinning, recipient limits and an audit log.
- **Local or remote.** Claude Code, Codex, Cursor and any other MCP client on the same
  machine use it over stdio. A hosted assistant reaches it as a **remote MCP server**
  (streamable HTTP + bearer token) through a Cloudflare Tunnel from an always-on Mac, or
  from a Linux server / Docker. Agents with shell access can use the CLI as an Agent
  Skill instead (`SKILL.md`).

> Status: v0.3, early. It has unit tests but has not yet been tested by many people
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
| Sending | Default: never through the agent. A human runs `approve` on a TTY, sees the exact message (hidden characters made visible), and types `y`. Opt-in: the agent sends a hash-pinned draft after you confirm in chat |
| From address | Must be in your `FROM_ADDRESSES` allowlist, so custom-domain addresses work and others are refused |
| Prompt-injection hygiene | Invisible characters (zero-width, bidi, Unicode tags) stripped; results wrapped as untrusted content |
| Also an Agent Skill | Same tools as a CLI with `--json` and a `SKILL.md` |

Pick whichever fits how much you want an agent to be able to do on its own.

## What it can do (v0.3)

| Area | Tools | Notes |
|---|---|---|
| Mail | `mail_list_folders`, `mail_search`, `mail_read` | IMAP `imap.mail.me.com:993` (SSL). Search by from, subject, since, unread. Text body, 8000 characters per page. Attachments are listed, not downloaded |
| Calendar | `calendar_list_calendars`, `calendar_list_events` | CalDAV `https://caldav.icloud.com`. Recurring events expanded, in your `DEFAULT_TIMEZONE` |
| Reminders | `reminders_list_lists`, `reminders_list` | macOS backend (`eventkit`): all lists, with due date, priority, flag, notes. Elsewhere (`caldav`): legacy lists only |
| Notes | `notes_list`, `notes_read` | macOS backend (`applescript`): list by folder, read as plain text. Elsewhere: a clear "needs the macOS backend" error |
| Briefing | `briefing` | One call: today's and upcoming events, overdue and due reminders, unread INBOX count and the 10 newest unread. Each part fails on its own |
| Drafts | `mail_draft_create`, `mail_reply`, `mail_draft_list` | `mail_reply` threads the reply (`In-Reply-To`, `References`, `Re:`), quotes the original and answers from the address the mail was sent to |
| Send | `mail_send` | Default: never sends, returns the `approve` command. With `ALLOW_AGENT_SEND=true`: sends the draft whose `sha256` you confirmed |
| Status | `icloud_status` | Shows the configuration, never the password. No network |

### About Reminders and Notes

Apple offers no network API for either: upgraded Reminders lists (iOS 13+) are not on
CalDAV, and Notes has no public protocol. So v0.3 reads them **from the apps on a Mac**
signed in to your iCloud account, through JXA (`osascript -l JavaScript`):

- `ICLOUD_REMINDERS_BACKEND=eventkit` (setup sets it on macOS). **Notes is off by default**
  because notes often hold passwords and account details; opt in with
  `ICLOUD_NOTES_BACKEND=applescript` only if you are comfortable giving your agent every note. The scripts are constants; arguments are passed as one JSON value, never
  pasted into code. Output is treated as untrusted (invisible characters stripped).
- **First run:** macOS asks "... wants to control Reminders / Notes" (Automation
  permission). Click **OK**. Run `python3 -m icloud_for_agents reminders` and
  `python3 -m icloud_for_agents notes` once in Terminal; the background service (a
  different process, `python3`) may ask again on the Mac's screen the first time the
  assistant uses them. If it was denied: System Settings > Privacy & Security >
  Automation.
- On Linux (or without the Mac apps), Reminders falls back to legacy CalDAV lists and
  Notes returns "needs the macOS backend". Nothing is made up.

## Quick start

```sh
git clone https://github.com/atukunare/icloud-for-agents.git && cd icloud-for-agents
python3 -m icloud_for_agents setup
```

`setup` asks for your Apple ID and an [app-specific password](https://account.apple.com)
(typed hidden), your send-from addresses and time zone. It writes
`~/.icloud-for-agents/config.env` (mode 600), saves the password in the macOS Keychain
(or in that file when there is no Keychain), and tests the login. Then it asks whether
your assistant may send mail after asking you in chat (default no) and, on a Mac,
sets up remote access for a hosted assistant (default yes; see
[Connect to a hosted assistant](#connect-to-a-hosted-assistant-remote-mcp)). The steps
below do the same by hand.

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

For a hosted assistant on the internet, see the next section.

## Connect to a hosted assistant (remote MCP)

A hosted AI assistant cannot start a process on your machine, so the server runs as
**streamable HTTP** (MCP 2025-06-18, `POST /mcp`, JSON responses) and the assistant calls
it with `Authorization: Bearer <token>`. There are two ways to host it.

### Path A: an always-on Mac (Mac mini) + Cloudflare Tunnel (recommended)

Everything works here, including Reminders and Notes.

```sh
brew install cloudflared                      # once (free, no Cloudflare account needed)
git clone https://github.com/atukunare/icloud-for-agents.git && cd icloud-for-agents
python3 -m icloud_for_agents setup            # press Enter at every remote question
```

`setup` then, by itself:

1. creates a 32-byte bearer token and stores it in the Keychain
   (service `icloud-for-agents-http`);
2. writes `~/Library/LaunchAgents/com.atukunare.icloud-for-agents.plist`
   (`serve --http` on `127.0.0.1:8765`, `KeepAlive`) and loads it with `launchctl`;
3. if `cloudflared` is installed, starts a second service
   (`com.atukunare.icloud-for-agents.tunnel`) running
   `cloudflared tunnel --url http://127.0.0.1:8765`, reads the
   `https://<random>.trycloudflare.com` address from its log;
4. prints a box with the two values to give your assistant: **Server URL**
   (`https://<random>.trycloudflare.com/mcp`) and **Token**. The token is printed only
   this once.

In the assistant, add a remote MCP server with transport **streamable HTTP**, that URL,
and the header `Authorization: Bearer <token>`.

Useful commands:

```sh
python3 -m icloud_for_agents url                  # current tunnel URL (+ /mcp)
python3 -m icloud_for_agents token                # new token (old one stops working), restarts the service
python3 -m icloud_for_agents install-service [--tunnel] [--port 8765]
python3 -m icloud_for_agents uninstall-service    # stop and remove both services
tail -f ~/.icloud-for-agents/logs/server.log ~/.icloud-for-agents/logs/tunnel.log
```

Keep in mind:

- **Quick-tunnel URLs change** whenever cloudflared restarts (reboot, network change).
  Run `url` and update the assistant. For a permanent address on your own domain, use a
  named tunnel instead of the quick-tunnel service:

  ```sh
  cloudflared tunnel login
  cloudflared tunnel create icloud-mcp
  cloudflared tunnel route dns icloud-mcp mcp.yourdomain.com
  cat > ~/.cloudflared/config.yml <<EOF
  tunnel: icloud-mcp
  credentials-file: $HOME/.cloudflared/<tunnel-id>.json
  ingress:
    - hostname: mcp.yourdomain.com
      service: http://127.0.0.1:8765
    - service: http_status:404
  EOF
  sudo cloudflared service install
  ```

  Then the URL is `https://mcp.yourdomain.com/mcp` (and you do not need `--tunnel`).
- The Mac must stay **awake and logged in** (launchd user agents, the Keychain and the
  Reminders/Notes apps need your login session): System Settings > Energy > Prevent
  automatic sleeping, and Users & Groups > Automatically log in (not available while
  FileVault is on; then log in once after every reboot).

### Path B: a Linux server / VPS (Docker or systemd)

Mail, Calendar, replies, drafts and sending work; Reminders and Notes need the Mac and
return a clear "needs the macOS backend" error (legacy CalDAV reminder lists still show).

**Docker Compose**

```sh
git clone https://github.com/atukunare/icloud-for-agents.git && cd icloud-for-agents
cp .env.example .env && chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # put it in MCP_HTTP_TOKEN
$EDITOR .env                                  # ICLOUD_USERNAME, ICLOUD_APP_PASSWORD, FROM_ADDRESSES, ...
docker compose up -d                          # server on 127.0.0.1:8765
docker compose --profile tunnel up -d         # optional: + Cloudflare Tunnel (TUNNEL_TOKEN)
```

The image is `python:3.12-slim`, runs as a non-root user, keeps the outbox and
`audit.jsonl` on the `/data` volume, and reads everything (password and token included)
from environment variables. For the tunnel profile, create a tunnel in Cloudflare Zero
Trust, copy its token into `TUNNEL_TOKEN`, and give it a public hostname pointing to
`http://icloud-mcp:8765`. Approve a draft yourself with
`docker compose exec icloud-mcp python -m icloud_for_agents approve`.

**systemd** (no Docker): see the commented steps in
[`deploy/systemd/icloud-for-agents.service`](deploy/systemd/icloud-for-agents.service).
It runs as an unprivileged user with an `EnvironmentFile` and listens on 127.0.0.1.

**Binding.** `serve --http` binds to `127.0.0.1` by default. Any other address (such as
`0.0.0.0` in a container) is refused unless you pass `--allow-remote-bind` (or set
`MCP_ALLOW_REMOTE_BIND=1`), and the server then prints a warning: it speaks plain HTTP, so
always put HTTPS in front (Cloudflare Tunnel, Caddy, nginx). Never expose the port
directly.

### HTTP endpoint details

| Request | Response |
|---|---|
| `POST /mcp` with a JSON-RPC request | `200`, `application/json`, one JSON-RPC response |
| `POST /mcp` with a notification or response | `202`, empty body |
| `initialize` | adds an `Mcp-Session-Id` header (later requests may send it; unknown ids are accepted, the server keeps no session state) |
| `GET /mcp`, `DELETE /mcp` | `405` (no SSE stream) |
| missing or wrong bearer token | `401` with `WWW-Authenticate: Bearer` |
| `Origin` header not in `MCP_HTTP_ALLOWED_ORIGINS` | `403` |
| body over 1 MB | `413` |
| `GET /healthz` | `200 ok`, no auth |

Tool calls run one at a time; logs (stderr or `logs/server.log`) contain method, path,
status and client IP, never bodies or headers.

## Sending mail

### Default: you approve in a terminal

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

### Replies

`mail_reply(uid=..., body="...", reply_all=false)` builds the reply for you: To is the
original `Reply-To` (or `From`), reply-all adds the other recipients as Cc without your
own addresses, the subject gets one `Re:`, `In-Reply-To` and `References` keep the thread,
and the first 2000 characters of the original are quoted below your text. The From
address is the `FROM_ADDRESSES` entry the original was sent to, so mail to your custom
domain is answered from your custom domain. `In-Reply-To` and `References` are part of
the draft hash.

### Opt-in: the assistant sends after you confirm in chat

Set `ALLOW_AGENT_SEND=true` (setup asks: "Let your assistant send mail after it asks you
in chat?"). Then `mail_send(draft_id, sha256)` sends, but only when:

- `sha256` matches the stored draft (so exactly the version you were shown goes out), the
  draft is not expired and not already sent;
- From is in `FROM_ADDRESSES`;
- there are at most `MAX_RECIPIENTS` recipients (default 5) and, if `SEND_ALLOWLIST` is
  set (`friend@example.com,@yourdomain.com`), every recipient matches it;
- fewer than `MAX_SENDS_PER_HOUR` (default 10) agent sends happened in the last hour.

Every attempt (sent, refused, failed) is appended to `~/.icloud-for-agents/audit.jsonl`:
time, draft id, from, to, subject, Message-ID, never the body. The tool descriptions and
server instructions tell the assistant to show you the exact draft and get your explicit
yes before calling `mail_send`.

## Security model

What it protects against:

- **An agent sending mail by itself** (default). `mail_send` does not send while
  `ALLOW_AGENT_SEND=false`. `approve` requires an interactive terminal (stdin and stdout
  are TTYs) and an explicit `y`.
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

- **Strangers on the internet** (remote mode). Every `/mcp` request needs the bearer
  token (32 random bytes, compared in constant time). The server binds to localhost; only
  the tunnel or your HTTPS proxy reaches it. Browser `Origin`s are refused unless listed.

What it does not protect against:

- **A prompt-injected agent when agent send is on.** With `ALLOW_AGENT_SEND=true`, an
  email, invite or note that tricks your assistant could make it call `mail_send`. The
  hash pinning, recipient cap, allowlist, rate limit and audit log reduce the damage, but
  **the only human check left is your assistant's own confirmation in chat**. Leave it off
  unless you trust that, and set `SEND_ALLOWLIST` if you can.
- **Anyone who has the token.** It is full read access to your mail, calendar, reminders
  and notes (and send, if enabled). Keep it secret; rotate it with `token`.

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

## Limitations (v0.3)

- Recurring events are expanded (DAILY/WEEKLY/MONTHLY/YEARLY with INTERVAL, COUNT, UNTIL,
  BYDAY, BYMONTHDAY, BYMONTH, EXDATE and moved instances). Rules with BYSETPOS or other
  rarer parts, and RDATE, are returned once with a warning.
- Time zones come from the system tz database; non-IANA `TZID`s (such as Windows names)
  are shown as local wall time with a warning.
- Reminders and Notes need the Mac backend (see above); first use needs the macOS
  Automation permission. Password-protected notes cannot be read.
- Quick-tunnel URLs change on restart (use a named tunnel for a fixed URL). Remote auth is
  a static bearer token, not OAuth.
- Attachments are listed but not downloaded. Messages over 20 MB are read from their
  first 5 MB.
- A search may have at most one non-ASCII field (`from` or `subject`).
- No moving, deleting, flagging or marking as read.
- Only plain-text drafts.
- Reminders/Notes scripts, launchd and the tunnel are tested with mocks only (CI runs on
  Linux); mail and calendar parsing against hand-written fixtures.

## Roadmap

- Reminders and Notes on Linux servers (no Mac) through an optional iCloud web (CloudKit) backend, e.g. via pyicloud. Needs the Apple ID password + 2FA and re-auth every 1-2 months; not official.
- OAuth for the remote transport.
- Creating reminders and events (with confirmation).
- Attachment download.

## License

MIT, Copyright (c) 2026 atukunare. See [LICENSE](LICENSE).
