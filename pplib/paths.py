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


def read_propresenter_api_port(library_root: Path | None = None) -> int | None:
    """Read the network API port from ProPresenter's own preferences files."""
    for folder in _preference_dirs(library_root):
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir(), key=lambda item: item.name.casefold()):
            if not path.is_file() or path.stat().st_size > 2_000_000:
                continue
            port = _port_from_preferences(path)
            if port is not None:
                return port
    return None


def _preference_dirs(library_root: Path | None) -> list[Path]:
    folders: list[Path] = []
    appdata = os.environ.get("APPDATA")
    local = os.environ.get("LOCALAPPDATA")
    if appdata:
        folders.append(Path(appdata) / "RenewedVision" / "ProPresenter" / "Preferences")
    if local:
        folders.append(Path(local) / "RenewedVision" / "ProPresenter" / "Preferences")
    if library_root is not None:
        support = library_root.parent if library_root.name.casefold() == "libraries" else library_root
        folders.append(support / "Configuration")
        folders.append(support / "Preferences")
    # Keep the first occurrence of each folder.
    unique: list[Path] = []
    seen: set[str] = set()
    for folder in folders:
        key = str(folder).casefold()
        if key not in seen:
            seen.add(key)
            unique.append(folder)
    return unique


def _port_from_preferences(path: Path) -> int | None:
    from pplib.wire import try_parse

    try:
        data = path.read_bytes()
    except OSError:
        return None
    message = try_parse(data, verify=False)
    if message is None:
        return None
    network = message.message(5)
    if network is None:
        return None
    settings = network.message(1)
    if settings is None:
        return None
    port = settings.varint(3, 0)
    if not 1 <= port <= 65535:
        return None
    # A preferences network block also stores the enable flag or the network name.
    if settings.first(1) is None and not settings.string(2):
        return None
    return port


def load_api_port(default: int = 50001) -> int:
    payload = _read_settings()
    try:
        port = int(payload.get("api_port", default))
    except (TypeError, ValueError):
        return default
    if 1 <= port <= 65535:
        return port
    return default


def save_api_port(port: int) -> None:
    payload = _read_settings()
    payload["api_port"] = port
    _write_settings(payload)


def load_title_weight(default: int = 70) -> int:
    payload = _read_settings()
    try:
        weight = int(payload.get("title_weight", default))
    except (TypeError, ValueError):
        return default
    if 0 <= weight <= 100:
        return weight
    return default


def save_title_weight(weight: int) -> None:
    payload = _read_settings()
    payload["title_weight"] = max(0, min(100, int(weight)))
    _write_settings(payload)


def _read_settings() -> dict:
    import json

    path = app_data_dir() / "settings.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_settings(payload: dict) -> None:
    import json

    path = app_data_dir() / "settings.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    temporary.replace(path)
