"""Scan a ProPresenter library and keep songs searchable."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from pplib.document import SONG_SUFFIXES, SongDocument, load_song, save_song
from pplib.edits import EditSpec, PreviewResult, SlideChange, apply_spec, spec_error
from pplib.search import PreparedText, SearchHit, prepare_text, search_prepared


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
        self.title_text = prepare_text(self.document.title)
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

    def scan(self) -> None:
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
        for path in files:
            document = load_song(path, self.root)
            if document.error:
                self.errors.append(f"{path.name}: {document.error}")
                continue
            self.songs.append(IndexedSong(document))

    def search(self, query: str) -> list[IndexedSong]:
        query = query.strip()
        if not query:
            return list(self.songs)
        hits: list[IndexedSong] = []
        for song in self.songs:
            title_text = song.title_text or prepare_text(song.title)
            lyric_text = song.lyric_text or prepare_text(song.lyrics)
            hit = search_prepared(title_text, lyric_text, query)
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

    def preview(self, spec: EditSpec, songs: list[IndexedSong] | None = None) -> PreviewResult:
        problem = spec_error(spec)
        if problem:
            return PreviewResult(error=problem)
        targets = songs if songs is not None else self.songs
        changes: list[SlideChange] = []
        touched: set[str] = set()
        for song in targets:
            for index, slide in enumerate(song.document.slides):
                after = apply_spec(slide.text, spec)
                if after == slide.text:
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
        return PreviewResult(changes, len(touched))

    def apply_preview(self, preview: PreviewResult, backup_dir: Path | None = None) -> list[str]:
        by_path: dict[str, list[SlideChange]] = {}
        for change in preview.changes:
            by_path.setdefault(change.song_path, []).append(change)
        failures: list[str] = []
        lookup = {str(song.path): song for song in self.songs}
        for path_text, changes in by_path.items():
            song = lookup.get(path_text)
            if song is None:
                failures.append(f"{path_text}: song is no longer in the index")
                continue
            texts = [slide.text for slide in song.document.slides]
            for change in changes:
                if change.slide_index >= len(texts) or texts[change.slide_index] != change.before:
                    failures.append(f"{song.title}: lyrics changed since the preview")
                    break
                texts[change.slide_index] = change.after
            else:
                try:
                    if backup_dir is not None:
                        _backup(song.path, self.root, backup_dir)
                    save_song(song.document, texts)
                except OSError as exc:
                    failures.append(f"{song.title}: {exc}")
                except ValueError as exc:
                    failures.append(str(exc))
        self.scan()
        return failures


def _backup(path: Path, root: Path, backup_dir: Path) -> None:
    try:
        relative = path.relative_to(root)
    except ValueError:
        relative = Path(path.name)
    destination = backup_dir / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(path.read_bytes())
