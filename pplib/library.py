"""Scan a ProPresenter library and keep songs searchable."""

from __future__ import annotations

import json
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from pplib.document import SONG_SUFFIXES, SlideText, SongDocument, load_song, save_song, stored_slide_texts
from pplib.edits import EditSpec, PreviewResult, SlideChange, apply_spec, compile_pattern, spec_error
from pplib.paths import app_data_dir
from pplib.search import DEFAULT_TITLE_WEIGHT, PreparedText, SearchHit, prepare_text, search_prepared

CACHE_VERSION = 2


@dataclass
class IndexedSong:
    document: SongDocument
    hit: SearchHit | None = None
    lyrics: str = ""
    title_text: PreparedText | None = None
    lyric_text: PreparedText | None = None
    prepare_cache: bool = True

    def __post_init__(self) -> None:
        if not self.prepare_cache:
            return
        self.lyrics = self.document.lyrics

    def prepare(self) -> None:
        if self.title_text is None:
            self.title_text = prepare_text(self.title)
        if self.lyric_text is None:
            self.lyric_text = prepare_text(self.lyrics)

    @property
    def title(self) -> str:
        return self.document.title

    @property
    def path(self) -> Path:
        return self.document.path


@dataclass
class LibraryIndex:
    root: Path
    songs: list[IndexedSong] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def scan(self, progress=None) -> None:
        self.songs = []
        self.errors = []
        if not self.root.exists():
            self.errors.append(f"Library folder not found: {self.root}")
            return
        files = [
            path
            for path in self.root.rglob("*")
            if path.is_file() and path.suffix.lower() in SONG_SUFFIXES and not path.name.endswith(".tmp")
        ]
        files.sort(key=lambda path: path.name.casefold())
        cached = _read_cache(self.root)
        fresh: dict[str, dict] = {}
        total = len(files)
        loaded: dict[str, SongDocument] = {}
        missing = [path for path in files if _cached_document(path, self.root, cached) is None]
        if len(missing) >= 40:
            loaded = _load_many(missing, self.root)
        for index, path in enumerate(files, start=1):
            document = _cached_document(path, self.root, cached)
            if document is None:
                document = loaded.get(str(path)) or load_song(path, self.root)
            if document.error:
                self.errors.append(f"{path.name}: {document.error}")
            else:
                song = IndexedSong(document)
                song.prepare()
                self.songs.append(song)
                fresh[str(path)] = _cache_entry(path, document)
            if progress is not None:
                progress(index, total)
        _write_cache(self.root, fresh)

    def search(self, query: str, title_weight: int = DEFAULT_TITLE_WEIGHT) -> list[IndexedSong]:
        query = query.strip()
        if not query:
            return list(self.songs)
        hits: list[IndexedSong] = []
        for song in self.songs:
            song.prepare()
            hit = search_prepared(song.title_text, song.lyric_text, query, title_weight)
            if hit is None:
                continue
            hits.append(
                IndexedSong(
                    song.document,
                    hit,
                    song.lyrics,
                    song.title_text,
                    song.lyric_text,
                    prepare_cache=False,
                )
            )
        hits.sort(key=lambda item: (-(item.hit.score if item.hit else 0), item.title.casefold()))
        return hits

    def preview(self, spec: EditSpec, songs: list[IndexedSong] | None = None, progress=None) -> PreviewResult:
        problem = spec_error(spec)
        if problem:
            return PreviewResult(error=problem)
        targets = songs if songs is not None else self.songs
        pattern = compile_pattern(spec) if spec.find else None
        changes: list[SlideChange] = []
        touched: set[str] = set()
        total = len(targets)
        for done, song in enumerate(targets, start=1):
            stored = stored_slide_texts(song.document)
            for index, slide in enumerate(song.document.slides):
                after = apply_spec(slide.text, spec, pattern)
                damaged = index < len(stored) and stored[index] != slide.text
                if after == slide.text and not damaged:
                    continue
                changes.append(
                    SlideChange(
                        str(song.path),
                        song.title,
                        slide.group,
                        index,
                        slide.text,
                        after,
                    )
                )
                touched.add(str(song.path))
            if progress is not None:
                progress(done, total)
        return PreviewResult(changes, len(touched))

    def apply_preview(self, preview: PreviewResult, backup_dir: Path | None = None, progress=None) -> list[str]:
        by_path: dict[str, list[SlideChange]] = {}
        for change in preview.changes:
            by_path.setdefault(change.song_path, []).append(change)
        failures: list[str] = []
        lookup = {str(song.path): song for song in self.songs}
        items = list(by_path.items())
        total = len(items)
        for done, (path_text, changes) in enumerate(items, start=1):
            song = lookup.get(path_text)
            if song is None:
                failures.append(f"{path_text}: song is no longer in the index")
            else:
                texts = [slide.text for slide in song.document.slides]
                stale = False
                for change in changes:
                    if change.slide_index >= len(texts) or texts[change.slide_index] != change.before:
                        failures.append(f"{song.title}: lyrics changed since the preview")
                        stale = True
                        break
                    texts[change.slide_index] = change.after
                if not stale:
                    try:
                        if backup_dir is not None:
                            _backup(song.path, self.root, backup_dir)
                        save_song(song.document, texts)
                        song.lyrics = song.document.lyrics
                        song.title_text = None
                        song.lyric_text = None
                        song.prepare()
                    except OSError as exc:
                        failures.append(f"{song.title}: {exc}")
                    except ValueError as exc:
                        failures.append(str(exc))
            if progress is not None:
                progress(done, total)
        return failures


def _load_job(item: tuple[str, str]) -> SongDocument:
    path_text, root_text = item
    document = load_song(Path(path_text), Path(root_text))
    for slide in document.slides:
        slide.ref = None
    return document


def _load_many(paths: list[Path], root: Path) -> dict[str, SongDocument]:
    workers = min(8, os.cpu_count() or 4)
    jobs = [(str(path), str(root)) for path in paths]
    try:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            documents = list(pool.map(_load_job, jobs, chunksize=8))
    except Exception:
        return {}
    return {str(document.path): document for document in documents}


def _cache_file() -> Path:
    return app_data_dir() / "library-index.json"


def _read_cache(root: Path) -> dict[str, dict]:
    path = _cache_file()
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if payload.get("version") != CACHE_VERSION or payload.get("root") != str(root):
        return {}
    entries = payload.get("songs")
    return entries if isinstance(entries, dict) else {}


def _write_cache(root: Path, songs: dict[str, dict]) -> None:
    payload = {"version": CACHE_VERSION, "root": str(root), "songs": songs}
    path = _cache_file()
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _cached_document(path: Path, root: Path, cached: dict[str, dict]) -> SongDocument | None:
    entry = cached.get(str(path))
    if not entry:
        return None
    try:
        stat = path.stat()
    except OSError:
        return None
    if entry.get("mtime_ns") != stat.st_mtime_ns or entry.get("size") != stat.st_size:
        return None
    slides = [
        SlideText(str(slide.get("group") or ""), str(slide.get("text") or ""), "cache", None)
        for slide in entry.get("slides") or []
    ]
    return SongDocument(
        path,
        str(entry.get("title") or path.stem),
        str(entry.get("library") or _library_name_from_cache(path, root)),
        str(entry.get("format") or "pro"),
        str(entry.get("uuid") or ""),
        slides,
    )


def _library_name_from_cache(path: Path, root: Path) -> str:
    try:
        relative = path.parent.relative_to(root)
    except ValueError:
        return path.parent.name
    if str(relative) == ".":
        return root.name
    return relative.parts[0]


def _cache_entry(path: Path, document: SongDocument) -> dict:
    stat = path.stat()
    return {
        "mtime_ns": stat.st_mtime_ns,
        "size": stat.st_size,
        "title": document.title,
        "library": document.library,
        "format": document.format,
        "uuid": document.uuid,
        "slides": [{"group": slide.group, "text": slide.text} for slide in document.slides],
    }


def _backup(path: Path, root: Path, backup_dir: Path) -> None:
    try:
        relative = path.relative_to(root)
    except ValueError:
        relative = Path(path.name)
    destination = backup_dir / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(path.read_bytes())
