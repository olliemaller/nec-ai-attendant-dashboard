# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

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
