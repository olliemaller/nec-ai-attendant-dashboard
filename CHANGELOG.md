# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.17.0] - 2026-12-30

### Changed

- **New licence.** Free for home and other non-commercial use under the PolyForm Noncommercial License 1.0.0; businesses
  need a business licence (COMMERCIAL.md). Version 0.16.0 and earlier stay under MIT. Nothing else changed.

## [0.16.0] - 2026-12-25

### Added

- The Health page starts with every part a call depends on (the phone line, AVA, speech, the language model, the
  attendant and Home Assistant) and says whether outside calls are being answered. Needs engine 0.19.0; with an older
  engine the page looks as before.

## [0.15.0] - 2026-12-25

### Added

- **Your contact names in phone alerts.** The dashboard now sends the names you save to the engine, so a message alert can
  say who a number belongs to. Needs engine 0.18.0; older engines are left alone.
- **Do not disturb** (Settings): a switch for each person. While it is on, outside callers asking for them can only leave
  a message; house phones and numbers marked "Always put through" still ring. Needs engine 0.18.0.
- **Search calls by what was said**, as well as by name and number. Needs engine 0.18.0.

### Fixed

- A contacts file that can't be read is no longer replaced when you save a contact: fix it or move it away first.

## [0.14.0] - 2026-12-24

### Added

- **We're away** (Settings): outside callers can only leave a message, all day, until you turn it off.
- **Weekend quiet hours** (Settings): their own start and end time. Left empty, weekends keep the weekday times;
  the same time in both means no quiet hours at weekends.
- **Daily summary of blocked callers** (Settings): the time for one alert listing the calls refused since the last
  one. It goes to the person chosen for message alerts.

Each appears once the engine has the setting (0.17.0).

## [0.13.0] - 2026-12-23

### Added

- **Message alerts** (Voice ID page): choose whose phone gets an alert when a caller leaves a message. Messages for
  someone with their own phone go to that phone. Shown once the engine has the `message_alerts` setting.

### Changed

- The recording waveform loads when you first press play, not when the call page opens, and decodes in less
  memory. Recordings over 10 MB (about 11 minutes) show a plain line instead; you can click it to jump too.

## [0.12.0] - 2026-12-23

### Changed

- **Always dark, with motion.** The light theme, its switch and `/theme` are gone. Pages slide, new live rows
  slide in and tiles tick over. The device's reduced-motion setting turns the motion off.

### Added

- A waveform above the recording player: click it to jump to that point.

### Security

- **Signed-out sessions stay signed out.** A sign-out was remembered only until the cookie it was sent with
  would have expired. A cookie renewed from the same sign-in lasts longer, so a copy of it worked again after
  that and could be renewed from then on. The same could happen after `session_hours` or `app_token_days` was
  raised and the dashboard restarted. Sign-outs are now kept without an end date (the latest 10,000).
  Sign-outs that an earlier version has already forgotten can't be restored; changing the password ends every
  session.
- **Guessing from many addresses no longer locks you out.** Sign-ins were already limited per address, but
  once `login_global_attempts` was reached nobody could sign in. An address that has signed in since the
  dashboard started is now held back only by its own limit. From a new address you may still have to wait for
  as long as the guessing goes on.
- **Guesses sent at the same moment are limited too.** A failed sign-in was counted only after its password had
  been checked, so a burst of guesses all got through. Each one now counts before the check.
- An app sign-in with malformed Unicode in the username or password gets 401 instead of a server error.

### Fixed

- **Mark all done** marks only the messages that were on the page. One that arrived since the page loaded stays
  new. The Done tab, which shows no new messages, no longer has the button.

## [0.11.3] - 2026-12-13

### Security

- **Sign-outs survive a restart.** Since 0.11.0 sessions outlive a restart, so signed-out sessions and app
  tokens are now kept in `server.data_dir` too (`revoked-sessions.json`, `revoked-app-tokens.json`). A
  copied cookie or a lost phone's token stays signed out after the dashboard restarts. Without a data
  folder they are kept in memory as before.
- **Plain HTTP warning.** `check-config` and start-up warn when the dashboard is reachable from other
  machines with `cookie_secure` off, and the README has an HTTPS section (Tailscale serve or Caddy).
- **Locked dependencies.** `requirements.txt` is a lock with hashes (source in `requirements.in`), which is
  what the engine's updater installs as root. Actions are pinned to commits, ruff to a version,
  dependabot watches actions and pip, and the release workflow grants `contents: write` only to its job.

The first update to this version installs the locked package versions, which may differ from the ones
installed now.

## [0.11.2] - 2026-12-07

### Fixed

- **Sign-in limit behind a reverse proxy**: the dashboard now takes the client address from
  `X-Forwarded-For`, but only when the request comes from 127.0.0.1 (a proxy such as Caddy on the same
  host). Before, every browser behind the proxy looked like 127.0.0.1, so one person's failed sign-ins
  could lock everyone out. A forwarded address sent from anywhere else is still ignored.

## [0.11.1] - 2026-12-06

Fixes from a visual check of every page in a browser, at desktop and phone widths, in both themes and with
large text. No new features.

### Fixed

- **Security log**: "Nothing here yet." lines up with the column headings instead of touching the card's edge.
  The filter's Show button matches the Calls page (same height and style as the fields). The time no longer
  wraps onto three lines. On phones each event is a short card, like the call list, instead of a table you
  have to scroll sideways. With an older engine, the "Connecting…" badge that never connected is gone.
  The Detail column no longer repeats the badge as an internal code (`unlocked`, `verify`…): it is empty
  then, names which lock (Voice, PIN), and names changed settings as the Voice ID page does. What a caller
  asked the house to do still shows as is. Live events get the same wording.
  An event that arrives while the page is open shows its time the same way as the rows below it, in the
  dashboard's timezone, and no longer has a stray dash in front of its badge.
- **Voice ID**: on phones the page no longer zooms out (a person's last checks made it wider than the
  screen). Recent checks fits its half-width card: name, check and score share a column, and the result
  sits under its badge, instead of the table running off the right edge. The phone picker's Save button is button-sized instead of half the card wide. "Needs voice AND
  PIN" sits in the card like the other settings instead of in a grey box. With an older engine there is no
  empty gap above Save. Both paragraphs under People use the same text size. Test approvals that got no
  answer or couldn't be sent show as a warning instead of a green tick.
- **Text fields without a type** (what a house phone dials, the AI model address and name, other homes,
  household and directory names) now look like every other field, in light and dark, instead of the
  browser's plain box.
- **Large text**: the call list scrolls sideways inside its card instead of cutting off columns and making
  the whole page scroll; Health's labels wrap instead of pushing values out of the card; the phone tab bar
  shortens long labels instead of growing wider than the screen.
- Health: a little room between the versions and "Last checked".

## [0.11.0] - 2026-12-06

Made for engine 0.12.1 or later. With an older engine the new parts show a short "update the engine" note.

### Added

- **Security log** (new page, under More): every security event the engine reports. That covers failed voice
  checks, wrong PINs, lockouts, PIN fallbacks, phone approvals denied or unanswered, house control from
  outside phones, unlocks and security-setting changes. New events appear live; history pages back 50 at a
  time, filters by kind and person, and each event links to its call. Callers show their last 3 digits only.
- **Phone approval on the Voice ID page**: each person shows "Approve on: <phone>" or "No phone set", and
  picks their phone from Home Assistant's mobile app phones (a list, not typed). **Send test approval** sends
  a harmless request through the engine's real approval path and reports Approved, Denied or No answer.
  Nothing is unlocked either way.
- **Lockouts**: each person shows whether their voice or their PIN is locked, with an **Unlock** button
  (logged as a security event).
- **Each person's last 10 checks**: score against their pass mark, passed or failed, the challenge round and
  how the call was confirmed.
- **Security settings**: what needs voice AND PIN (house control, messages, who's home), rounds of words,
  how soon an answer must start, how long to wait for a phone approval, and whether approval is required.
  Each comes with plain-English help and the trade-off.
- **Calls** show how a household caller was confirmed: Voice, PIN only, Voice + PIN, or "+ phone".
- **Health** lists the engine and dashboard versions together, next to the updates for each.

### Changed

- **Setting up from a mobile** (engine 0.11.2): press the button, then call the house from your mobile
  within the set-up time; you go straight to set-up. Asking for voice setup still works from numbers
  that aren't on the Always put through list.

### Fixed

- **Restarts no longer sign you out.** The session cookie only depends on `server.secret_key`. When that is
  unset, a key is now made once and kept in the data folder (`session.key`, mode 600) instead of a new
  random one on every start. A session in use is renewed past half its life, so only a dashboard left
  alone for `session_hours` signs out. An engine restart, update or refused token shows "Engine offline";
  it never sends you to sign in.
- The live feed now closes with "Signed out" when the session has ended. Before, a refusal before the socket
  opened looked like a dropped connection, so the page kept reconnecting.

## [0.10.2] - 2026-12-06

### Added

- **Voice ID shows which phones are set up.** Each person reads "House phone ✓ · Mobile —", from the
  engine's new `phones` list (engine 0.10.1). With an older engine, someone who is set up shows the house
  phone only. `/api/app/voice` passes `phones` on too.
- **Setting up from a mobile** is explained on the Voice ID page and in the set-up box: press the button,
  call the house, ask for voice setup, then type the code. This adds a second voiceprint and keeps the
  house-phone one.
- The demo engine has one person set up on both phones and one on the house phone only.

## [0.10.1] - 2026-12-05

### Fixed

- **Updates install again.** The sign-in page shows the version once more (in a meta tag), which the updater
  checks to confirm a new version is running; 0.10.0 hid it with the footer and was rolled back.

## [0.10.0] - 2026-12-05

### Added

- **JSON API for the AI attendant app** under `/api/app/`: sign in for a bearer token (`app_token_days`,
  default 30), status, live, calls with transcript and recording, messages, contacts and lists, voice ID state.

### Changed

- **Feels like an Apple app.** Phones and tablets get a tab bar with Live, Calls, Messages, Contacts and
  More (the other sections, and signing out); iPad in landscape and the Mac get a sidebar. Hover looks only
  where there is a pointer that hovers, no grey flash on tap, 44 px controls on touch screens, the status bar
  follows a forced light or dark theme, and the dashboard can be added to the Home Screen.
- **Faster page switches.** Pages that need several things from the engine ask for them at the same time
  (Live, Contacts, Stats, Health, Learning), and static files are cached for a year under a URL that changes
  whenever any of them does.

## [0.9.0] - 2026-12-04

### Added

- **Health → Engine shows Skills for AVA** (engine 0.7.0): on or off, its port, AVA calls open now, and
  whether voice ID and the keypad PIN can reach the phone system.

## [0.8.0] - 2026-12-03

### Changed

- **Voice ID page** (engine 0.6.0): each enrolled person shows their own pass mark, and "How a check works"
  explains the stronger check (six random words straight away, sounding more like you than anyone else in the
  house, keypad PIN for unlisted numbers and the house, failed checks sent to your phone).

## [0.7.0] - 2026-12-03

### Added

- **Test call page** (needs engine 0.5.0). Runs a pretend caller through the attendant, from a
  ready-made script ("Ask for someone", "Leave a message", ...) or your own lines, as an unknown
  caller, a known contact or a house phone, optionally after hours. The result shows what the
  attendant said, whether it would have put the caller through, and how long the caller waited for
  each reply, split into the wait for the end of speech, the words and the first sound. Nothing
  happens for real: no phone rings, no message is saved and nothing is announced. Older engines
  get a note to update.

## [0.6.0] - 2026-12-01

### Added

- **Learning page** (needs engine 0.4.0). Shows what the attendant has picked up between calls:
  - **Rules:** the nightly review's suggestions, each with its reason and links to the calls behind
    it, to approve (after editing if you like) or turn down; the rules in use, to edit or remove;
    your own rules; and *Review today's calls now*. Rules about transfers, permissions, security or
    the house are refused by the engine.
  - **Callers it remembers:** the note per number, to edit (the engine then never overwrites it) or
    forget, which also forgets how that number sounds.
  - **Settings:** remember callers, suggest and use rules, and the time of the nightly review.
- The mock engine serves fictional learning data for the demo and the tests.

## [0.5.0] - 2026-11-30

### Added

- **Settings tabs.** Settings now has four tabs: Calls, Phones and people, Other homes, and AI and
  speech. Every change is saved straight to the engine, so nothing needs editing on the server.
  - **Phones and people:** the household name, this home's short name, the house phones (extension
    and who or which room), who to ring when a caller asks for "someone", whether only listed house
    phones get house control, the greetings, the recording notice and pronunciations.
  - **Other homes:** add, edit and remove other homes the house phones can ask about or control
    through that home's Home Assistant. Paste a long-lived token for each one; it's stored on the
    engine only and never shown again.
  - **AI and speech:** the language model's address, name and slot, the speech-to-text model,
    speaking speed and how long to keep the call log. A banner offers to restart the engine when a
    change only takes effect after a restart.
- **Voice ID → Security:** the match level, failed checks allowed, how long set-up waits and the
  number to dial for set-up.
- **Install updates from Health.** When a check finds a newer engine or dashboard, an Install button
  asks the engine's updater to install it. The updater checks the release against its SHA256SUMS,
  backs up, installs, restarts and checks health, and rolls back by itself if anything fails.
  Progress is shown live. Needs engine 0.3.0 or later.
- **Restart the engine** from Health or the AI and speech tab (refused while a call is on).
- Releases now include `SHA256SUMS`, which the engine's updater needs.
- Mock engine: the new settings, other-home tokens, restart and a simulated install.

### Fixed

- House phone rows on narrow screens: names are no longer cut off by a wide extension box.

## [0.4.2] - 2026-11-30

### Fixed

- Health → Updates: when the installed version is newer than the latest release, it now reads
  "0.2.0 · latest release 0.1.0" with "Newer than the release", not an arrow back to the older one.

## [0.4.1] - 2026-11-29

### Changed

- Voice ID set-up shows a four-digit code to type on the call, and the full dial string, for phone
  systems that don't pass the extension number to the attendant.

## [0.4.0] - 2026-11-29

### Added

- **Voice ID page** (`/voice`, in the menu). For each person in the phone directory: set up their
  voice (press the button, then dial the attendant from their own house phone and repeat six
  sentences, with live progress), set or remove a PIN (4 to 6 digits, typed twice, no 1111 or
  1234), and delete their voice ID. Shows recent voice, PIN and set-up checks with their scores.
  Needs an engine with voice ID (`/api/v1/voice`); with an older engine the page says it's off.
- Mock engine: a fictional household with voice ID, and a simulated set-up call.

## [0.3.1] - 2026-11-29

### Changed

- New logos: the AI attendant icon (a handset and voice bars on the Oliver brand grid) in the
  header, on the sign-in page and as the favicon, following light and dark mode; the "OM." mark
  and lock-ups in `brand/logos/`, with usage notes in `brand/README.md`.
- README banner in light and dark versions.

## [0.3.0] - 2026-11-29

### Added

- The Oliver brand: `brand/oliver-tokens.css` (colours for light and dark, type scale, spacing,
  radii, shadows, motion and focus ring as `--o-*` custom properties), Inter self-hosted under
  the SIL Open Font License, a short guide in `brand/README.md`, and
  `brand/check_contrast.py`, which checks every text and status colour against WCAG AA.
- `python -m dashboard.mock_engine --stress` adds very long names and messages for checking
  layouts.

### Changed

- A black-and-white redesign on the brand tokens, matching maller.com.au: one-row header with
  text links, black (white in dark mode) primary buttons and switches, pill-shaped buttons,
  hairline cards with no shadows, figures in a single divided strip with small mono labels.
- Live and call pages: the attendant speaks in black bubbles, the caller in grey; "Answered
  in" stands out in bold instead of blue; a call in progress shows a pulsing red dot.
- Settings: section titles sit inside their cards, and the save bar floats with a shadow and
  an amber dot while there are unsaved changes.
- Stats: the two series are black and grey (dashed), with a matching legend.
- Messages: new messages carry a black edge marker and the selected filter shows its count in
  black.
- Sign in: the app icon, a larger form and a quiet background light.
- Colour is kept for meaning only: green, amber and red for status. Blue is gone.
- Favicon and header mark use the app icon from maller.com.au.

### Fixed

- A transcript's system line ("Answered on the outside line.") and its time now sit on one
  line instead of two.

## [0.2.0] - 2026-11-29

### Changed

- Settings rewritten in plain English after a visual test: grouped as "When the attendant
  answers" (with quiet hours), "How the attendant sounds" and "Recording"; the technical
  numbers moved under a closed "Fine-tuning" section with normal values given. The voice is a
  list with readable names ("Heart (American woman)"). A bar shows unsaved changes, and leaving
  with unsaved changes asks first. The save bar no longer covers the voice help text.
- Contacts: the allow and block lists are now "Always put through" and "Blocked", with what
  each one does.
- Call timings read "Answered in", "Heard in" and "Whole reply" instead of First words, STT
  and LLM.

### Fixed

- Live: the recent calls, the Last call tile and the active-call count now refresh when a call
  ends, on a timer, after a dropped live connection and when a phone wakes up; previously they
  only changed on a full reload ("No calls yet" and "—" after a call).
- Settings: voice names now follow the engine's rule (Kokoro names such as `af_heart`). The old
  suggestions were Piper names the engine refuses, and any refusal showed as "Engine
  unavailable"; the engine's message now appears on the form.
- Signing out now revokes the session on the server, so a copied cookie stops working, and
  closes the live feed.
- Calls search only looked through the newest 200 calls; it now pages through the history
  (2,000 calls per page of results) and can carry on further.
- A call the engine never closed (for example after a restart mid-call) showed as "In
  progress" forever and took over the Live page; it now shows as "Unfinished".
- Long names, numbers or messages without spaces no longer stretch the page sideways.
- The `back` field on message forms accepted `/\host`-style paths; redirects now accept
  same-site paths only.
- Odd or broken data from the engine (wrong types, missing fields, NaN) no longer causes a
  server error; a slow engine fails after `engine.timeout_s` instead of 30 seconds.
- Bidi-override characters in caller speech or names can no longer reorder what's shown.
- The phone tab bar replaced the sideways-scrolling nav; tile links no longer overlap labels.
- Double taps on a form send it once. `HEAD` works on `/healthz` and `/login`.
- Recordings stream through with the engine's own range handling instead of being downloaded
  whole for every range Safari asks for.

### Added

- After-hours settings (on/off, from, until).
- Contacts: names for numbers, shown on calls, messages, lists and stats; add from a call.
- Call page: plain-text transcript export, call back, block or allow the caller.
- Messages: new-message badge on the tab and in the title, mark all done.
- Live: one-tap switch for answering the outside line.
- Calls: date filter, Unfinished filter, flagged-call badge.
- Stats: how calls ended, most frequent callers, calls by time of day, average call length.
- Health: model timings, recordings disk space (if the engine reports it), API response time,
  and a **Check for updates** button: the only thing that ever looks outside the LAN, and only
  when pressed.
- Optional newer-engine settings `background_ratio` and `ask_name_prompt` when present.

## [0.1.0] - 2026-11-28

### Added

- First release of the LAN dashboard for the nec-ai-attendant engine.
- Pages: Live (streaming transcript over the engine's `/api/events` WebSocket), Calls
  (filter by caller, mode, outcome and length), Call detail (chat-style transcript with
  per-turn STT, LLM and first-words timings, tool-call chips, recording player and
  download), Messages inbox, Allow and block lists, Settings, Stats and Health.
- Single admin sign-in with an argon2 password hash, signed session cookies, CSRF tokens
  on every POST, same-origin checks and a rate limit on failed sign-ins.
- Engine bearer token kept on the server; the browser only talks to the dashboard.
- Light and dark themes (follows the system, or pick one), mobile layout, no CDN or
  external requests.
- Mock engine (`python -m dashboard.mock_engine`) with fictional sample data, simulated
  live calls and generated WAV recordings.
- Dockerfile, systemd unit for a Proxmox LXC, pytest suite and GitHub Actions CI.
