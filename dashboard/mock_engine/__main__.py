"""Run the mock engine: ``python -m dashboard.mock_engine [--port 8099] [--token mock-token]``."""

from __future__ import annotations

import argparse

import uvicorn

from . import create_mock_app
from .data import enable_stress


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m dashboard.mock_engine",
        description="Mock NEC AI attendant engine with fictional sample data",
    )
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--token", default="mock-token", help="bearer token to accept")
    parser.add_argument("--seed", type=int, default=7, help="seed for the sample data")
    parser.add_argument(
        "--interval",
        type=float,
        default=30.0,
        help="seconds between simulated live calls (0 to disable)",
    )
    parser.add_argument("--turn-delay", type=float, default=2.0, help="seconds between turns")
    parser.add_argument(
        "--stress", action="store_true", help="add very long names and messages, for visual tests"
    )
    args = parser.parse_args(argv)
    if args.stress:
        enable_stress()
    print(f"Mock engine on http://{args.bind}:{args.port} (token: {args.token})")
    uvicorn.run(
        create_mock_app(args.token, args.seed, args.interval, args.turn_delay),
        host=args.bind,
        port=args.port,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
