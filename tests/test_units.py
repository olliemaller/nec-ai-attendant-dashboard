"""Formatting, charts, config and the mock engine's sample data."""

from __future__ import annotations

import io
import wave

import pytest

from dashboard.charts import bar_chart, line_chart
from dashboard.config import ConfigError, load_settings
from dashboard.formatting import duration, milliseconds, normalise_number, phone
from dashboard.mock_engine.audio import make_wav
from dashboard.mock_engine.data import generate

from .conftest import _HASH


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("0491570110", "0491 570 110"),
        ("+61491570110", "0491 570 110"),
        ("0398765432", "03 9876 5432"),
        ("1300123456", "1300 123 456"),
        ("201", "201"),
        (None, "Unknown"),
    ],
)
def test_phone(raw, shown):
    assert phone(raw) == shown


@pytest.mark.parametrize(
    ("raw", "stored"),
    [
        ("0491 570 110", "0491570110"),
        ("+61 491 570 110", "0491570110"),
        ("(03) 9876-5432", "0398765432"),
        ("+44 20 7946 0000", "+442079460000"),
        ("12", None),
        ("abc", None),
        ("", None),
        ("0491;570110", None),
    ],
)
def test_normalise_number(raw, stored):
    assert normalise_number(raw) == stored


def test_duration_and_ms():
    assert duration(65) == "1:05"
    assert duration(3725) == "1:02:05"
    assert duration(None) == "—"
    assert milliseconds(820) == "820 ms"
    assert milliseconds(1530) == "1.5 s"
    assert milliseconds(None) == "—"


def test_charts_render_svg():
    per_day = [
        {"date": f"2026-11-{d:02d}", "calls": d % 5, "messages": d % 3, "transfers": d % 2}
        for d in range(1, 31)
    ]
    svg = bar_chart(per_day, "calls", "Calls")
    assert svg.startswith('<svg class="chart"') and svg.endswith("</svg>")
    assert svg.count("<title>") == 30
    assert 'role="img"' in svg
    lines = line_chart(per_day, [("messages", "Messages"), ("transfers", "Transfers")])
    assert lines.count("<polyline") == 2
    assert ">Messages</text>" in lines and ">Transfers</text>" in lines
    assert bar_chart([], "calls", "Calls").endswith("</svg>")


def test_config_file_and_env(tmp_path):
    cfg = tmp_path / "dashboard.toml"
    cfg.write_text(
        f'[server]\nbind = "192.0.2.20"\n[engine]\nurl = "http://10.0.0.5:8099/"\ntoken = "abc"\n'
        f'[auth]\npassword_hash = "{_HASH}"\n'
    )
    s = load_settings(cfg, env={})
    assert s.bind == "192.0.2.20"
    assert s.engine_url == "http://10.0.0.5:8099"
    assert s.secret_key_generated
    s2 = load_settings(
        cfg,
        env={"DASHBOARD_PORT": "9000", "DASHBOARD_ENGINE_TOKEN": "xyz", "DASHBOARD_COOKIE_SECURE": "true"},
    )
    assert s2.port == 9000 and s2.engine_token == "xyz" and s2.cookie_secure is True


def test_check_config_warns_about_plain_http_off_this_machine(tmp_path, capsys, monkeypatch):
    from dashboard.__main__ import main

    monkeypatch.delenv("DASHBOARD_COOKIE_SECURE", raising=False)
    cfg = tmp_path / "dashboard.toml"
    cfg.write_text(f'[server]\nbind = "192.0.2.20"\n[auth]\npassword_hash = "{_HASH}"\n')
    assert main(["-c", str(cfg), "check-config"]) == 0
    assert "cookie_secure" in capsys.readouterr().out
    cfg.write_text(f'[server]\nbind = "127.0.0.1"\n[auth]\npassword_hash = "{_HASH}"\n')
    assert main(["-c", str(cfg), "check-config"]) == 0
    assert "cookie_secure" not in capsys.readouterr().out  # behind a TLS proxy on this machine: fine


def test_config_requires_password_hash(tmp_path):
    cfg = tmp_path / "dashboard.toml"
    cfg.write_text("[server]\nport = 8098\n")
    with pytest.raises(ConfigError, match="hash-password"):
        load_settings(cfg, env={})


def test_config_rejects_bad_values(tmp_path):
    cfg = tmp_path / "dashboard.toml"
    cfg.write_text(
        f'[server]\ntimezone = "Mars/Olympus"\nsecret_key = "short"\n[auth]\npassword_hash = "{_HASH}"\n'
    )
    with pytest.raises(ConfigError) as exc:
        load_settings(cfg, env={})
    assert "timezone" in str(exc.value) and "secret_key" in str(exc.value)
    with pytest.raises(ConfigError, match="not found"):
        load_settings(tmp_path / "missing.toml", env={})


def test_example_configs_parse(tmp_path):
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    demo = load_settings(root / "config.demo.toml", env={})
    assert demo.engine_token == "mock-token"
    with pytest.raises(ConfigError, match="password_hash"):
        load_settings(root / "config.example.toml", env={})


def test_sample_data_is_fictional():
    calls, messages = generate(seed=1, days=30)
    assert calls and messages
    for c in calls:
        if c["mode"] == "outside":
            assert c["caller"].startswith("0491570"), c["caller"]
    for m in messages:
        if m["callback_number"]:
            assert m["callback_number"].startswith("0491570")
    assert calls[0]["started_at"] > calls[-1]["started_at"]


def test_sample_wav():
    data = make_wav([{"role": "attendant", "text": "Hello there"}, {"role": "caller", "text": "Hi"}])
    with wave.open(io.BytesIO(data)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (8000, 1, 2)
        assert w.getnframes() > 0


def test_run_trusts_forwarded_client_ip_from_loopback_only(monkeypatch):
    """Behind Caddy the login limiter must see the browser's IP, and nobody else may set it."""
    import uvicorn

    import dashboard.app
    from dashboard.__main__ import main

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.setattr(dashboard.app, "create_app", lambda settings: None)
    assert main(["--config", "config.demo.toml"]) == 0
    assert seen["proxy_headers"] is True
    assert seen["forwarded_allow_ips"] == "127.0.0.1"
