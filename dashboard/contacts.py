"""Household contacts: names for phone numbers, kept by the dashboard.

The engine's allow and block lists hold bare numbers. Contacts give those numbers (and any
other caller) a name the household chose, shown instead of the name a caller gave on the
call, which is whatever they said and so can't be trusted.

Contacts live in ``contacts.json`` in the dashboard's data folder (``server.data_dir``, or
systemd's ``$STATE_DIRECTORY``). Without a writable folder the dashboard still runs; the
contacts are simply read-only (or empty).
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import unicodedata
from pathlib import Path

from .formatting import normalise_number

log = logging.getLogger("dashboard.contacts")

MAX_CONTACTS = 2000
MAX_NAME = 60
# Saving would replace everybody in a file that may only have a typo.
UNREADABLE = "contacts.json can't be read, so the name wasn't saved. Fix it, or move it away to start again."


def number_key(value: str | None) -> str:
    """The digits used to match a caller to a contact (+61 4xx and 04xx are the same number)."""
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 11 and digits.startswith("61"):
        digits = "0" + digits[2:]
    return digits


def clean_name(value: str) -> str | None:
    """A display name with control and bidi-override characters removed, or None if empty."""
    out = "".join(
        ch for ch in str(value) if unicodedata.category(ch) not in ("Cc", "Cf", "Cs") or ch in ("‍",)
    )
    out = " ".join(out.split())[:MAX_NAME]
    return out or None


class Contacts:
    def __init__(self, data_dir: str | os.PathLike[str] | None):
        self.path: Path | None = Path(data_dir) / "contacts.json" if data_dir else None
        self._lock = threading.Lock()
        self._mtime: float | None = None
        self._items: dict[str, dict[str, str]] = {}
        self.error: str | None = None
        self._load()

    # --- storage -------------------------------------------------------------------
    @property
    def writable(self) -> bool:
        if self.path is None:
            return False
        folder = self.path.parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        return os.access(folder, os.W_OK) and (not self.path.exists() or os.access(self.path, os.W_OK))

    def _load(self) -> None:
        if self.path is None or not self.path.is_file():
            self.error = None
            return
        try:
            mtime = self.path.stat().st_mtime
            if mtime == self._mtime:
                self.error = None
                return
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError("not a list")
        except (OSError, ValueError) as exc:
            self.error = f"Could not read {self.path.name}: {exc}"
            log.warning("%s", self.error)
            return
        items: dict[str, dict[str, str]] = {}
        for row in data:
            if not isinstance(row, dict):
                continue
            number = normalise_number(str(row.get("number", "")))
            name = clean_name(str(row.get("name", "")))
            if number and name:
                items[number_key(number)] = {"number": number, "name": name}
        self._items = items
        self._mtime = mtime
        self.error = None

    def _save(self) -> None:
        assert self.path is not None
        rows = sorted(self._items.values(), key=lambda r: r["name"].casefold())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".contacts-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(rows, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        self._mtime = self.path.stat().st_mtime
        self.error = None

    # --- reads -----------------------------------------------------------------------
    def all(self) -> list[dict[str, str]]:
        with self._lock:
            self._load()
            return sorted(self._items.values(), key=lambda r: r["name"].casefold())

    def name_for(self, number: str | None) -> str | None:
        key = number_key(number)
        if len(key) < 3:
            return None
        with self._lock:
            self._load()
            item = self._items.get(key)
        return item["name"] if item else None

    def names(self) -> dict[str, str]:
        """number key -> name, for matching many calls at once."""
        with self._lock:
            self._load()
            return {k: v["name"] for k, v in self._items.items()}

    # --- writes ----------------------------------------------------------------------
    def set(self, number: str, name: str) -> str | None:
        """Add or rename a contact. Returns an error message, or None when saved."""
        clean_number = normalise_number(number)
        if clean_number is None:
            return "Enter a phone number of 3 to 15 digits."
        clean = clean_name(name)
        if clean is None:
            return "Enter a name."
        if not self.writable:
            return "Contacts can't be saved: the dashboard has no writable data folder."
        with self._lock:
            self._load()
            if self.error:
                return UNREADABLE
            key = number_key(clean_number)
            if key not in self._items and len(self._items) >= MAX_CONTACTS:
                return f"The contact list is limited to {MAX_CONTACTS:,} people."
            self._items[key] = {"number": clean_number, "name": clean}
            try:
                self._save()
            except OSError as exc:
                log.warning("saving contacts failed: %s", exc)
                return "Contacts could not be saved. Check the dashboard's data folder."
        return None

    def remove(self, number: str) -> str | None:
        if not self.writable:
            return "Contacts can't be saved: the dashboard has no writable data folder."
        with self._lock:
            self._load()
            if self.error:
                return UNREADABLE
            if self._items.pop(number_key(number), None) is not None:
                try:
                    self._save()
                except OSError as exc:
                    log.warning("saving contacts failed: %s", exc)
                    return "Contacts could not be saved. Check the dashboard's data folder."
        return None
