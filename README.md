<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/olliemaller/nec-ai-attendant-dashboard/main/images/banner-dark.png">
    <img src="https://raw.githubusercontent.com/olliemaller/nec-ai-attendant-dashboard/main/images/banner.png" alt="AI Attendant Dashboard" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/olliemaller/nec-ai-attendant-dashboard/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/olliemaller/nec-ai-attendant-dashboard/ci.yml?branch=main&style=for-the-badge&label=checks&labelColor=000000" alt="Checks"></a>
  <img src="https://img.shields.io/badge/Python-3.12%2B-FFFFFF?style=for-the-badge&logo=python&logoColor=white&labelColor=000000" alt="Python 3.12+">
  <a href="https://github.com/olliemaller/nec-ai-attendant-dashboard/blob/main/LICENSE.md"><img src="https://img.shields.io/badge/licence-PolyForm%20Noncommercial-FFFFFF?style=for-the-badge&labelColor=000000" alt="Licence"></a>
  <a href="https://maller.com.au/projects/ai-phone-attendant/"><img src="https://img.shields.io/badge/Read-the%20write--up-FFFFFF?style=for-the-badge&labelColor=000000" alt="Read the write-up"></a>
  <a href="https://maller.com.au/"><img src="https://img.shields.io/badge/Site-maller.com.au-FFFFFF?style=for-the-badge&labelColor=000000" alt="maller.com.au"></a>
</p>

<p align="center">
  <b>A self-hosted web dashboard for <a href="https://github.com/olliemaller/nec-ai-attendant">nec-ai-attendant</a>, the AI phone attendant for NEC phone systems.</b><br>
  Watch calls live, read transcripts with per-turn timings, play recordings, clear the message inbox, manage allow and block lists and change the attendant's settings from any phone or laptop on your home network.
</p>

---

The dashboard only talks to the engine's HTTP API. It never touches the engine's database, and
the engine's API token stays on the server.

How the whole system fits together is written up in
[nec-ai-attendant-writeup](https://github.com/olliemaller/nec-ai-attendant-writeup).

> **Keep it on your LAN.** This is a single-user admin tool for a home network. Do not forward
> its port to the internet. If you need it away from home, use a VPN (WireGuard, Tailscale) to
> reach your LAN instead.

![Live call view](docs/screenshots/live-dark.png)

## Features

- **Live**: the call in progress, with the transcript streaming in turn by turn over the
  engine's `/api/events` WebSocket, a call timer and a toast when a message is taken. The
  tiles and the recent calls refresh as soon as a call ends (and every 20 seconds anyway,
  every 5 while the live feed is down), and it catches up after a dropped connection or a
  phone waking from sleep. One tap turns answering the outside line on or off.
- **Calls**: every call with caller, mode, outcome, duration and average first-words latency,
  and how a household caller was confirmed (Voice, PIN only, Voice + PIN, "+ phone" for a phone
  approval; engine 0.12.1).
  Search by name (contact or given), number, date, mode, outcome and length; searches look
  through the 2,000 most recent calls per page and carry on from there.
- **Call detail**: a chat-style transcript with speech-to-text, language model and first-words
  timings on each turn, tool calls shown as chips (click for arguments and result), an audio
  player for the recording and a WAV download, a plain-text export, and one tap to call back,
  save the caller as a contact, or put them on the allow or block list.
- **Messages**: new and done messages, one-tap call back, mark done or new, mark all shown done, and a
  badge on the Messages tab (and in the browser tab's title) with the number of new messages.
- **Contacts and lists**: names for the numbers that call, shown instead of the name a caller
  gives (which can't be trusted); add or remove allow- and block-list numbers, or edit a list
  as text.
- **Settings**: answering the outside line on or off, after-hours messages-only window, voice
  (Kokoro voice names), barge-in level and echo factor, maximum call length and call recording.
  With engine 0.17+: an away switch, weekend quiet hours and a daily summary of blocked callers.
  Settings a newer engine adds (`background_ratio`, `ask_name_prompt`) appear when it reports them.
- **Voice ID**: set up each person's voice from the house phone or, while a set-up waits, by
  calling the house from their mobile (they go straight to set-up). Each person shows which phones
  are set up, their pass mark, their PIN, which check is locked out (with **Unlock**), the phone that
  approves for them (picked from Home Assistant's mobile app phones, with **Send test approval**)
  and their last 10 checks: score against the pass mark, result, challenge round and how the call
  was confirmed. Security settings, each with what it costs you: match level, lockout, what needs
  voice AND PIN, rounds of words, how soon an answer must start, the approval wait and whether
  approval is required. **Message alerts** picks whose phone hears about messages for people without one
  (with an engine that has the setting).
- **Security log**: failed voice checks, wrong PINs, lockouts, PIN fallbacks, phone approvals
  denied or unanswered, house control from outside phones, unlocks and security-setting changes,
  live as they happen and with history; filter by kind and person, each linked to its call.
  Callers show their last 3 digits only.
- **Test call**: runs a pretend caller through the attendant from a ready-made script or your own
  lines (unknown caller, known contact or house phone, optionally after hours) and shows each
  reply with how long the caller waited, split into end of speech, words and first sound. Nothing
  happens for real: no phone rings, no message is saved and nothing is announced. Needs engine 0.5.0.
- **Learning**: the attendant's short note on each caller, to edit or forget, and the rules it
  suggests for how it talks. Suggested rules aren't used until
  you approve them; caller notes are used straight away. Needs engine 0.4.0.
- **Stats**: calls, messages and transfers per day over 7, 30 or 90 days, how calls ended, the
  most frequent outside callers, calls by time of day, average call length and latencies.
- **Health**: whether outside calls are being answered and every part a call depends on (needs engine
  0.19.0 with `ava_health_url` and `phone_line` set), engine reachability, the engine and dashboard versions, uptime, the STT, LLM and TTS
  models in use, their timings, recordings disk space (when the engine reports it) and a **Check for
  updates** button that offers to install a newer engine or dashboard.
- Always dark, with motion that holds still when you ask for reduced motion, a thumb-friendly
  tab bar on phones, keyboard and screen-reader friendly.
- The black-and-white look comes from the shared brand tokens in [`brand/`](brand/):
  one CSS file of colours, type, spacing and motion, with Inter self-hosted. Every text and
  status colour meets WCAG AA (`python brand/check_contrast.py`).

The dashboard shows what the engine offers, so keep both up to date: message alerts need engine
0.15.0, and "We're away", weekend quiet hours and the daily summary need 0.17.0, and
your contact names in message alerts, do not disturb and searching calls by what was said need
0.18.0, and the call path on the Health page needs 0.19.0. With an engine
older than 0.12.1, the Security log, phone approval, Unlock and each person's last checks show a
short "update the engine" note instead.

### Everything stays on your network

The dashboard loads nothing from the internet: no CDN fonts, scripts or styles, no analytics,
no external images. A strict Content Security Policy (`default-src 'self'`) enforces it, and a
test checks that every page only references its own files. The one exception is the **Check
for updates** button on the Health page: pressing it asks the engine to look up the latest
releases (the engine makes those requests, never the browser or the dashboard). Nothing checks
automatically, on page load or on a timer. Release-note links open only when you click them.

## Screenshots

| | |
|---|---|
| ![Calls](docs/screenshots/calls.png) | ![Call detail](docs/screenshots/call-detail.png) |
| ![Messages](docs/screenshots/messages.png) | ![Stats](docs/screenshots/stats.png) |
| ![Settings](docs/screenshots/settings.png) | ![Lists](docs/screenshots/lists.png) |
| ![Health](docs/screenshots/health.png) | |

<p>
  <img src="docs/screenshots/mobile-messages.png" alt="Messages on a phone" width="260">
  <img src="docs/screenshots/mobile-calls.png" alt="Calls on a phone" width="260">
</p>

All screenshots use the built-in mock engine and fictional data.

## Try it with the mock engine

You don't need a phone system to try the dashboard. The mock engine implements the same API with
fictional sample data (the Example household, numbers from the 0491 570 range reserved for
fiction), simulates a live call every 30 seconds and generates WAV recordings from soft tones.

```bash
git clone https://github.com/olliemaller/nec-ai-attendant-dashboard.git
cd nec-ai-attendant-dashboard
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

python -m dashboard.mock_engine &              # http://127.0.0.1:8099, token "mock-token"
python -m dashboard --config config.demo.toml  # http://127.0.0.1:8098
```

Open <http://127.0.0.1:8098> and sign in as `admin` with the password `attendant-demo`.

Mock engine options: `--port`, `--token`, `--seed`, `--interval` (seconds between simulated
calls, `0` to turn them off) and `--turn-delay`.

## Install

You need Python 3.12 or newer and a running nec-ai-attendant engine with `api_token` set.

### With pip

```bash
git clone https://github.com/olliemaller/nec-ai-attendant-dashboard.git
cd nec-ai-attendant-dashboard
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

cp config.example.toml dashboard.toml
python -m dashboard hash-password        # paste the output into auth.password_hash
python -c "import secrets; print(secrets.token_urlsafe(48))"   # paste into server.secret_key
# set engine.url and engine.token, and server.bind if you want to reach it from the LAN
python -m dashboard check-config
python -m dashboard
```

`python -m dashboard` reads `./dashboard.toml`, then
`/etc/nec-ai-attendant-dashboard/dashboard.toml`, or the file given with `--config`.

### With Docker

```bash
docker build -t nec-ai-attendant-dashboard .
docker run -d --name attendant-dashboard --restart unless-stopped \
  -p 192.0.2.20:8098:8098 \
  -v /srv/attendant-dashboard/dashboard.toml:/etc/nec-ai-attendant-dashboard/dashboard.toml:ro \
  nec-ai-attendant-dashboard
```

Publish the port on your LAN address (here `192.0.2.20`), not on every interface. Inside the
container the dashboard listens on `0.0.0.0:8098`. You can also pass settings as environment
variables instead of a file (see the table below), for example `-e DASHBOARD_ENGINE_TOKEN=...`.

### In a Proxmox LXC with systemd

1. On the Proxmox host shell, create a small Debian container (1 core, 512 MB RAM and 4 GB disk
   are plenty) with the community script, and give it a static LAN address:

   ```bash
   bash -c "$(curl -fsSL https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/debian.sh)"
   ```

   The dashboard can also share the engine's container if you prefer.

2. Inside the container:

   ```bash
   apt update && apt install -y python3 python3-venv git
   useradd --system --home-dir /opt/nec-ai-attendant-dashboard --shell /usr/sbin/nologin attendant-dashboard
   git clone https://github.com/olliemaller/nec-ai-attendant-dashboard.git /opt/nec-ai-attendant-dashboard
   cd /opt/nec-ai-attendant-dashboard
   python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

   install -d -m 750 -o root -g attendant-dashboard /etc/nec-ai-attendant-dashboard
   install -m 640 -o root -g attendant-dashboard config.example.toml /etc/nec-ai-attendant-dashboard/dashboard.toml
   .venv/bin/python -m dashboard hash-password
   nano /etc/nec-ai-attendant-dashboard/dashboard.toml   # password_hash, secret_key, engine url and token, bind
   .venv/bin/python -m dashboard --config /etc/nec-ai-attendant-dashboard/dashboard.toml check-config

   cp deploy/nec-ai-attendant-dashboard.service /etc/systemd/system/
   systemctl daemon-reload
   systemctl enable --now nec-ai-attendant-dashboard
   journalctl -u nec-ai-attendant-dashboard -f
   ```

3. Browse to `http://<container address>:8098`.

To update: `cd /opt/nec-ai-attendant-dashboard && git pull && .venv/bin/pip install -r requirements.txt && systemctl restart nec-ai-attendant-dashboard`.

## Configuration

Settings come from the TOML file; the environment variables override it.

| Key | Environment variable | Default | Meaning |
|---|---|---|---|
| `server.bind` | `DASHBOARD_BIND` | `127.0.0.1` | Address to listen on. Use the host's LAN address, or `0.0.0.0` behind a firewall. |
| `server.port` | `DASHBOARD_PORT` | `8098` | Port to listen on. |
| `server.secret_key` | `DASHBOARD_SECRET_KEY` | random | Signs session cookies; at least 32 characters. If unset, one is made once and kept in the data folder as `session.key`; only without a writable data folder do sessions end on restart. |
| `server.cookie_secure` | `DASHBOARD_COOKIE_SECURE` | `false` | Mark cookies `Secure`. Turn on when serving over HTTPS (see [HTTPS](#https)). |
| `server.session_hours` | | `12` | How long a sign-in lasts. |
| `server.app_token_days` | | `30` | How long an app stays signed in. |
| `server.timezone` | `DASHBOARD_TIMEZONE` | `Australia/Melbourne` | Time zone for dates and times on screen. |
| `server.data_dir` | `DASHBOARD_DATA_DIR` | `$STATE_DIRECTORY` | Folder for `contacts.json` and the signed-out sessions and app tokens. Without a writable folder, contacts are read-only and a restart forgets sign-outs. |
| `engine.url` | `DASHBOARD_ENGINE_URL` | `http://127.0.0.1:8099` | The engine's HTTP API. |
| `engine.token` | `DASHBOARD_ENGINE_TOKEN` | empty | The engine's `api_token`. Never sent to browsers. |
| `engine.timeout_s` | | `5` | Timeout for engine requests. |
| `auth.username` | `DASHBOARD_USERNAME` | `admin` | The admin username. |
| `auth.password_hash` | `DASHBOARD_PASSWORD_HASH` | required | argon2 hash from `python -m dashboard hash-password`. |
| `auth.login_attempts` | | `5` | Failed sign-ins allowed per client address in the window. |
| `auth.login_window_s` | | `900` | The rate-limit window in seconds. |
| `auth.login_global_attempts` | | `50` | Failed sign-ins allowed across all addresses in the window; then only addresses that have signed in since the dashboard started may try. |

`DASHBOARD_CONFIG` can point at the config file instead of `--config`.

Commands:

- `python -m dashboard` (or `python -m dashboard run --bind ... --port ...`) runs the dashboard.
- `python -m dashboard hash-password` prints an argon2 hash. It reads the password from standard
  input when that isn't a terminal.
- `python -m dashboard check-config` validates the configuration and exits.

## HTTPS

Over plain HTTP the password, the session cookie, recordings and transcripts cross your network
unencrypted. Keep `server.bind = "127.0.0.1"` and put HTTPS in front, then set
`cookie_secure = true`:

- **Tailscale**: `tailscale serve --bg 8098`, then open `https://<machine>.<tailnet>.ts.net`.
- **Caddy** on the same machine, with its own local certificate authority:

  ```
  dashboard.home.arpa {
      tls internal
      reverse_proxy 127.0.0.1:8098
  }
  ```

The dashboard takes the client address and scheme (`X-Forwarded-For`, `X-Forwarded-Proto`) only from a
proxy on 127.0.0.1, so run the proxy on the same machine. `check-config` and start-up warn when the
dashboard is reachable from other machines without `cookie_secure`.

## Security notes

- **LAN only.** There is one admin account and no multi-factor sign-in. Never expose the port to
  the internet; use a VPN to reach it from outside.
- **Passwords** are stored only as argon2id hashes. Changing the hash signs every session out.
- **Sessions** are HMAC-signed, `HttpOnly`, `SameSite=Lax` cookies that expire after
  `session_hours` without use (a session in use is renewed past half its life, keeping its CSRF
  token). Restarting or updating the engine or the dashboard never signs anyone out: the cookie
  only depends on `server.secret_key` (made once and kept in the data folder when unset). Lax so a link from a notification opens the dashboard signed in; cross-site
  POSTs still carry no cookie. Signing out revokes that session on the server too, so a
  copied or renewed cookie stops working for good, also after a restart when `server.data_dir` is
  set; the live feed closes within 30 seconds. Set `cookie_secure = true` behind HTTPS ([HTTPS](#https)).
- **CSRF**: every POST needs a per-session token and a same-origin `Origin` header when the
  browser sends one. The sign-in form has its own token.
- **Sign-in rate limit**: after `login_attempts` failures from one address within
  `login_window_s`, sign-ins from it are refused (HTTP 429) until the window passes. A second,
  overall limit slows down guessing from many addresses. It doesn't apply to an address that has
  signed in since the dashboard started, so such guessing can't lock you out there; signing in from
  a new address may have to wait for as long as the guessing goes on. Failed attempts are logged.
- **App tokens**: the AI attendant app signs in with the same username and password (same rate
  limit) and gets a bearer token signed like a session but with its own salt, so it can't be used
  as a cookie or the reverse. It lasts `app_token_days` (default 30); signing out revokes it and
  changing the password signs the app out too. The `/api/app/` routes accept only that token.
- **Engine token**: the dashboard adds the bearer token on the server. Browsers only ever talk to
  the dashboard, including for recordings and the live event stream.
- **Headers**: a strict Content Security Policy (no inline scripts or styles, no third-party
  hosts), `X-Frame-Options: DENY`, `nosniff`, `no-store` caching for pages and no server banner.
- **Caller speech is untrusted.** Everything the engine reports is escaped, bidi-override and
  control characters are removed, `tel:` links are built from digits only, and release-note
  links must be `https`. Redirect targets must be same-site paths.
- **Recordings** are personal information. The dashboard streams them only to a signed-in
  session and never caches them. Check the call-recording laws in your state before turning
  recording on.
- The process needs no special privileges. The Docker image runs it as a non-root user, and the
  systemd unit runs it as a system user with a read-only view of the system.

## App API

JSON for the native AI attendant app (iPhone, iPad, Mac), on the same port. Every route except
sign-in needs `Authorization: Bearer <token>`; a browser cookie is not accepted, so no CSRF token
is needed. Errors are `{"ok": false, "error": "..."}` with 400, 401, 404, 429 or 502.

| Route | What |
| --- | --- |
| `POST /api/app/sign-in` `{"username", "password"}` | `{"token", "expires_in", "version"}`; 401 wrong, 429 rate limited |
| `POST /api/app/sign-out` | Revokes the token |
| `GET /api/app/status` | Engine status (as `/api/status`), `api_ms`, `new_messages`, `dashboard_version` |
| `GET /api/app/live` | `status`, `active` (call in progress with turns), `recent`, `new_messages` |
| `GET /api/app/calls?limit=&before=` | `{"calls", "before"}`; pass `before` back for older calls |
| `GET /api/app/calls/{id}` | `{"call"` (with `turns`)`, "messages", "recording_url"}` |
| `GET /api/app/calls/{id}/recording` | The WAV, range requests passed through |
| `GET /api/app/messages?status=new\|done\|all` | `{"messages", "counts"}` |
| `POST /api/app/messages/{id}` `{"status": "new"\|"done"}` | Mark read or unread |
| `GET /api/app/contacts` | `{"contacts"` (with `allow`, `block`)`, "allow", "block", "writable"}` |
| `POST /api/app/contacts` `{"action": "save"\|"remove", "number", "name"}` | Add, rename or remove a contact |
| `POST /api/app/lists/{allow\|block}` `{"action": "add"\|"remove", "number", "name"}` | Always put through or blocked |
| `GET /api/app/voice` | `{"enabled", "people", "enrolment"}`; enrolling and PINs stay on the web |

## Development

```bash
pip install -r requirements-dev.txt
ruff check . && ruff format --check .
python -m pytest
```

The tests run the dashboard against the mock engine in-process (and on a real port for the
WebSocket proxy), covering sign-in, rate limiting, sessions, CSRF, proxying, recordings,
settings, lists, contacts, messages, update checks, hostile engine data and every page.

To refresh the screenshots:

```bash
pip install playwright && python -m playwright install chromium
python -m dashboard.mock_engine --interval 12 --turn-delay 0.8 &
python -m dashboard --config config.demo.toml &
python scripts/screenshots.py
```

`python -m dashboard.mock_engine --stress` adds very long names and messages for checking
layouts. The dashboard serves a copy of `brand/oliver-tokens.css` and `brand/fonts/` from
`dashboard/static/`; change the brand copy first and copy it across (a test checks they match).

### Engine API used

The dashboard uses the engine endpoints documented in the engine's `docs/API.md`: `GET /api/status`,
`GET /api/calls`, `GET /api/calls/{id}`, `GET /api/calls/{id}/recording` (range requests are
passed through), `GET /api/messages`, `POST /api/messages/{id}`, `GET`/`PUT /api/lists/{allow|block}`,
`PUT /api/contacts` (from engine 0.18.0),
`GET`/`PUT /api/settings`, `GET /api/stats`, `GET /api/v1/updates`, `POST /api/v1/updates/check`,
`GET /api/v1/test-call/scripts`, `POST /api/v1/test-call`, the learning endpoints under
`/api/v1/learning`, `GET /api/v1/homes`, `PUT /api/v1/homes/{key}/token`,
`POST /api/v1/restart`, `GET`/`POST /api/v1/updates/install`, the voice ID endpoints under
`/api/v1/voice`, `GET /api/v1/health`, and from engine 0.12.1 `GET /api/v1/security`, `DELETE
/api/v1/voice/people/{person}/lockout`, `GET /api/v1/approval/services` and `POST
/api/v1/approval/test`, plus the `/api/events` WebSocket (including its `security` events).

It copes with an older or newer engine: missing fields show as "—", unknown settings are never
sent back, and these optional extras are shown when an engine sends them: `status.disk`
(`recordings_count`, `recordings_bytes`, `free_bytes`, `total_bytes`), `status.timings`
(`stt_ms`, `llm_ms`, `tts_ms`, `first_words_ms`), `status.after_hours_now`, `stats.avg_tts_ms`
and a message's `caller_number`.

## Related projects

- [nec-ai-attendant](https://github.com/olliemaller/nec-ai-attendant): the engine.
- [nec-ai-attendant-writeup](https://github.com/olliemaller/nec-ai-attendant-writeup): the story
  and how-to.
- [ha-nec-pbx](https://github.com/olliemaller/ha-nec-pbx): Home Assistant integration for NEC
  phone systems.

## Licence

**Using this at home? It's free. Install it, change it and share it.** Charities, schools and government can use it free
too. If you pass on a copy or your own version, keep the `Required Notice` lines that credit Oliver Maller.

**Using it for a business?** That needs a paid [business licence](COMMERCIAL.md), which helps pay for the work. Not sure
which you are, or want to try it first? [Just ask](https://maller.com.au/#contact).

The full terms are the [PolyForm Noncommercial License 1.0.0](LICENSE.md). The Inter font keeps its own licence, the SIL Open Font License.

Version 0.16.0 and earlier stay under the MIT licence.

## Contributing

Bug reports, ideas and fixes are welcome. For code, please read the short summary in [CONTRIBUTING.md](CONTRIBUTING.md).
