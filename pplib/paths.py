"""Locate the ProPresenter support folder on Windows."""

from __future__ import annotations

import os
from pathlib import Path


def documents_dir() -> Path:
    home = Path.home()
    candidates = [
        Path(os.environ["USERPROFILE"]) / "Documents" if os.environ.get("USERPROFILE") else None,
        home / "Documents",
        home / "OneDrive" / "Documents",
    ]
    for candidate in candidates:
        if candidate and candidate.is_dir():
            return candidate
    return home / "Documents"


def read_base_path() -> Path | None:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    settings = Path(appdata) / "RenewedVision" / "ProPresenter" / "PathSettings.proPaths"
    if not settings.is_file():
        # Older installs used a slightly different folder name.
        alt = Path(appdata) / "RenewedVision" / "ProPresenter" / "Preferences" / "PathSettings.proPaths"
        settings = alt if alt.is_file() else settings
    if not settings.is_file():
        return None
    try:
        text = settings.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        marker = "Base="
        if marker in line:
            value = line.split(marker, 1)[1].split(";", 1)[0].strip().strip('"')
            value = value.replace("\\\\", "\\")
            if value:
                return Path(value)
    return None


def default_support_dir() -> Path:
    configured = read_base_path()
    if configured and configured.exists():
        return configured
    return documents_dir() / "ProPresenter"


def default_libraries_dir() -> Path:
    return default_support_dir() / "Libraries"


def default_playlists_dir() -> Path:
    return default_support_dir() / "Playlists"


def app_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    path = Path(base) / "ProPresenterLibrary"
    path.mkdir(parents=True, exist_ok=True)
    return path
