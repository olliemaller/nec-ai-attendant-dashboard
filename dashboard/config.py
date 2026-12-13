"""Configuration loading.

Configuration comes from a TOML file (see ``config.example.toml``) with a small set of
environment-variable overrides, which suit Docker and systemd ``EnvironmentFile=`` use.
"""

from __future__ import annotations

import os
import secrets
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_CONFIG_PATHS = (
    Path("dashboard.toml"),
    Path("/etc/nec-ai-attendant-dashboard/dashboard.toml"),
)

ENV_OVERRIDES = {
    "DASHBOARD_BIND": ("server", "bind", str),
    "DASHBOARD_PORT": ("server", "port", int),
    "DASHBOARD_SECRET_KEY": ("server", "secret_key", str),
    "DASHBOARD_COOKIE_SECURE": ("server", "cookie_secure", "bool"),
    "DASHBOARD_TIMEZONE": ("server", "timezone", str),
    "DASHBOARD_DATA_DIR": ("server", "data_dir", str),
    "DASHBOARD_ENGINE_URL": ("engine", "url", str),
    "DASHBOARD_ENGINE_TOKEN": ("engine", "token", str),
    "DASHBOARD_USERNAME": ("auth", "username", str),
    "DASHBOARD_PASSWORD_HASH": ("auth", "password_hash", str),
}


class ConfigError(Exception):
    """Raised when the configuration is missing or invalid."""


@dataclass
class Settings:
    bind: str = "127.0.0.1"
    port: int = 8098
    secret_key: str = ""
    cookie_secure: bool = False
    session_hours: float = 12.0
    app_token_days: float = 30.0
    timezone: str = "Australia/Melbourne"
    data_dir: str = ""
    engine_url: str = "http://127.0.0.1:8099"
    engine_token: str = ""
    engine_timeout_s: float = 5.0
    username: str = "admin"
    password_hash: str = ""
    login_attempts: int = 5
    login_window_s: int = 900
    login_global_attempts: int = 50
    secret_key_generated: bool = field(default=False, repr=False)

    @property
    def plain_http_on_lan(self) -> bool:
        """Reachable from other machines without cookie_secure: the password and session cross in clear."""
        return not self.cookie_secure and self.bind not in ("127.0.0.1", "::1", "localhost")

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def validate(self) -> None:
        problems = []
        if not self.password_hash:
            problems.append(
                "auth.password_hash is empty: run `python -m dashboard hash-password` "
                "and put the result in the config file"
            )
        elif not self.password_hash.startswith("$argon2"):
            problems.append("auth.password_hash must be an argon2 hash ($argon2id$...)")
        if not self.username:
            problems.append("auth.username must not be empty")
        if not self.engine_url.startswith(("http://", "https://")):
            problems.append("engine.url must start with http:// or https://")
        if not (1 <= self.port <= 65535):
            problems.append("server.port must be between 1 and 65535")
        if self.secret_key and len(self.secret_key) < 32:
            problems.append("server.secret_key must be at least 32 characters")
        if self.login_attempts < 1 or self.login_window_s < 1:
            problems.append("auth.login_attempts and auth.login_window_s must be positive")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            problems.append(f"server.timezone {self.timezone!r} is not a known time zone")
        if problems:
            raise ConfigError("; ".join(problems))


def _to_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_settings(path: str | os.PathLike[str] | None = None, *, env=None) -> Settings:
    """Load settings from ``path`` (or the default locations) plus environment overrides."""
    env = os.environ if env is None else env
    data: dict = {}
    chosen: Path | None = None
    if path is None and env.get("DASHBOARD_CONFIG"):
        path = env["DASHBOARD_CONFIG"]
    if path is not None:
        chosen = Path(path)
        if not chosen.is_file():
            raise ConfigError(f"config file not found: {chosen}")
    else:
        chosen = next((p for p in DEFAULT_CONFIG_PATHS if p.is_file()), None)
    if chosen is not None:
        try:
            data = tomllib.loads(chosen.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{chosen}: {exc}") from exc

    for var, (section, key, kind) in ENV_OVERRIDES.items():
        if var in env and env[var] != "":
            raw = env[var]
            value = _to_bool(raw) if kind == "bool" else kind(raw)
            data.setdefault(section, {})[key] = value

    server = data.get("server", {})
    engine = data.get("engine", {})
    auth = data.get("auth", {})
    try:
        settings = Settings(
            bind=str(server.get("bind", Settings.bind)),
            port=int(server.get("port", Settings.port)),
            secret_key=str(server.get("secret_key", "")),
            cookie_secure=bool(server.get("cookie_secure", False)),
            session_hours=float(server.get("session_hours", Settings.session_hours)),
            app_token_days=float(server.get("app_token_days", Settings.app_token_days)),
            timezone=str(server.get("timezone", Settings.timezone)),
            # systemd sets $STATE_DIRECTORY when the unit has StateDirectory=.
            data_dir=str(server.get("data_dir") or env.get("STATE_DIRECTORY", "").split(":")[0]),
            engine_url=str(engine.get("url", Settings.engine_url)).rstrip("/"),
            engine_token=str(engine.get("token", "")),
            engine_timeout_s=float(engine.get("timeout_s", Settings.engine_timeout_s)),
            username=str(auth.get("username", Settings.username)),
            password_hash=str(auth.get("password_hash", "")),
            login_attempts=int(auth.get("login_attempts", Settings.login_attempts)),
            login_window_s=int(auth.get("login_window_s", Settings.login_window_s)),
            login_global_attempts=int(auth.get("login_global_attempts", Settings.login_global_attempts)),
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"invalid config value: {exc}") from exc

    if not settings.secret_key:
        settings.secret_key = _saved_secret(settings.data_dir)
        if not settings.secret_key:
            settings.secret_key = secrets.token_urlsafe(48)
            settings.secret_key_generated = True
    settings.validate()
    return settings


def _saved_secret(data_dir: str) -> str:
    """With no server.secret_key, a key kept in the data folder (made once, mode 600), so a restart or an
    update doesn't sign everyone out. "" when there is no writable data folder."""
    if not data_dir:
        return ""
    path = Path(data_dir) / "session.key"
    try:
        if path.is_file():
            key = path.read_text(encoding="utf-8").strip()
            if len(key) >= 32:
                return key
        key = secrets.token_urlsafe(48)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(key + "\n")
        return key
    except OSError:
        return ""
