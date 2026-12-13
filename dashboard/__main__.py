"""Command line: ``python -m dashboard [run|hash-password|check-config]``."""

from __future__ import annotations

import argparse
import getpass
import logging
import sys

from . import __version__
from .config import ConfigError, load_settings

PLAIN_HTTP = (
    "Note: server.cookie_secure is off and the dashboard is reachable from other machines: the password, "
    "session cookie, recordings and transcripts cross the network unencrypted. Put it behind HTTPS "
    "(README: HTTPS) and set cookie_secure = true."
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m dashboard", description="NEC AI attendant LAN dashboard")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-c", "--config", help="path to dashboard.toml")
    sub = parser.add_subparsers(dest="command")
    run = sub.add_parser("run", help="run the dashboard (default)")
    run.add_argument("--bind", help="override server.bind")
    run.add_argument("--port", type=int, help="override server.port")
    sub.add_parser("hash-password", help="print an argon2 hash for auth.password_hash")
    sub.add_parser("check-config", help="validate the configuration and exit")
    args = parser.parse_args(argv)

    if args.command == "hash-password":
        from .security import hash_password

        if sys.stdin.isatty():
            first = getpass.getpass("New dashboard password: ")
            second = getpass.getpass("Repeat password: ")
            if first != second:
                print("Passwords do not match.", file=sys.stderr)
                return 1
        else:
            first = sys.stdin.readline().rstrip("\n")
        if len(first) < 12:
            print("Use at least 12 characters.", file=sys.stderr)
            return 1
        print(hash_password(first))
        return 0

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = load_settings(args.config)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    if args.command == "check-config":
        print(f"OK: dashboard on {settings.bind}:{settings.port}, engine {settings.engine_url}")
        if settings.secret_key_generated:
            print("Note: server.secret_key is not set; sessions will end on every restart.")
        if not settings.engine_token:
            print("Note: engine.token is empty; the engine will probably reject requests.")
        if settings.plain_http_on_lan:
            print(PLAIN_HTTP)
        return 0

    if getattr(args, "bind", None):
        settings.bind = args.bind
    if getattr(args, "port", None):
        settings.port = args.port

    import uvicorn

    from .app import create_app

    if settings.plain_http_on_lan:
        logging.getLogger("dashboard").warning(PLAIN_HTTP)
    if settings.bind in ("0.0.0.0", "::"):
        logging.getLogger("dashboard").warning(
            "Listening on all interfaces. Keep this dashboard on your LAN; never forward it to the internet."
        )
    uvicorn.run(
        create_app(settings),
        host=settings.bind,
        port=settings.port,
        # Caddy (or any proxy) on the same host passes the real client IP; trust it from loopback only.
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
        server_header=False,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
