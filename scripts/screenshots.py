"""Take README screenshots with Playwright against a running demo.

    python -m dashboard.mock_engine --interval 4 --turn-delay 0.6 &
    python -m dashboard --config config.demo.toml &
    python scripts/screenshots.py [--url http://127.0.0.1:8098] [--chrome /usr/bin/google-chrome]

Needs ``pip install playwright`` and ``python -m playwright install chromium`` (or an
installed Chrome passed with --chrome).
"""

from __future__ import annotations

import argparse
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
PAGES = [
    ("calls", "/calls"),
    ("call-detail", None),  # first call with a recording, found at run time
    ("messages", "/messages"),
    ("lists", "/lists"),
    ("settings", "/settings"),
    ("stats", "/stats"),
    ("health", "/health"),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8098")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", default="attendant-demo")
    parser.add_argument("--chrome", help="path to a Chrome/Chromium binary")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        launch = {"executable_path": args.chrome} if args.chrome else {}
        browser = p.chromium.launch(**launch)
        for scheme in ("light", "dark"):
            ctx = browser.new_context(
                viewport={"width": 1280, "height": 860},
                device_scale_factor=1,
                color_scheme=scheme,
                locale="en-AU",
                timezone_id="Australia/Melbourne",
                reduced_motion="reduce",  # stills, not frames caught mid fade-in
            )
            page = ctx.new_page()
            page.goto(args.url + "/login")
            if scheme == "light":
                page.wait_for_timeout(900)  # let the card's entrance animation finish
                page.screenshot(path=str(OUT / "login.png"))
            page.fill("#username", args.username)
            page.fill("#password", args.password)
            page.click("button[type=submit]")
            page.wait_for_url(re.compile(r".*/live$"))

            # Live: wait for a simulated call to stream a few turns.
            try:
                page.wait_for_selector("#live-transcript .turn--attendant ~ .turn--caller", timeout=30000)
                page.wait_for_timeout(2500)
            except Exception:
                pass
            page.screenshot(path=str(OUT / f"live-{scheme}.png"))
            if scheme == "dark":
                ctx.close()
                continue

            for name, path in PAGES:
                if path is None:
                    page.goto(args.url + "/calls?outcome=message&mode=outside")
                    href = page.get_attribute("table a.row-link", "href")
                    path = href or "/calls"
                page.goto(args.url + path)
                if path == "/health" and page.locator("text=Check for updates").count():
                    page.click("text=Check for updates")  # the mock engine never goes online
                    page.goto(args.url + "/health")
                page.wait_for_load_state("networkidle")
                page.screenshot(path=str(OUT / f"{name}.png"), full_page=name not in ("calls", "settings"))
            ctx.close()

        mobile = browser.new_context(
            viewport={"width": 390, "height": 844},
            device_scale_factor=2,
            is_mobile=True,
            has_touch=True,
            color_scheme="dark",
            locale="en-AU",
            timezone_id="Australia/Melbourne",
            reduced_motion="reduce",
        )
        page = mobile.new_page()
        page.goto(args.url + "/login")
        page.fill("#username", args.username)
        page.fill("#password", args.password)
        page.click("button[type=submit]")
        page.wait_for_url(re.compile(r".*/live$"))
        page.goto(args.url + "/messages")
        page.screenshot(path=str(OUT / "mobile-messages.png"))
        page.goto(args.url + "/calls")
        page.screenshot(path=str(OUT / "mobile-calls.png"))
        mobile.close()
        browser.close()
    print(f"Saved screenshots to {OUT} at {time.strftime('%H:%M:%S')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
