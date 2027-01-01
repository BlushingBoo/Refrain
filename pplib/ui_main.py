"""Main window for the ProPresenter library tool."""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QMimeData, QRect, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDrag, QFont, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSplitter,
    QStatusBar,
    QStyledItemDelegate,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from pplib.api import ProPresenterApi
from pplib.edits import EditSpec, PreviewResult
from pplib.library import IndexedSong, LibraryIndex
from pplib.paths import (
    app_data_dir,
    default_libraries_dir,
    default_playlists_dir,
    load_api_port,
    load_title_weight,
    read_propresenter_api_port,
    save_api_port,
    save_title_weight,
)
from pplib.playlist import PlaylistFile, list_playlists
from pplib.search import DEFAULT_TITLE_WEIGHT, Span, find_spans, highlight_html

STYLE = """
QMainWindow, QDialog, QWidget { background: #1c1f24; color: #e8eaed; font-size: 14px; }
QLineEdit, QTextBrowser, QListWidget, QTableWidget, QComboBox {
    background: #12151a; color: #e8eaed; border: 1px solid #3a414c; border-radius: 6px; padding: 6px;
}
QPushButton { background: #2d6cdf; color: white; border: 0; border-radius: 6px; padding: 8px 12px; }
QPushButton:disabled { background: #3a414c; color: #9aa3ad; }
QPushButton#secondary { background: #343b46; }
QLabel#muted { color: #9aa3ad; }
QHeaderView::section { background: #262b33; color: #e8eaed; padding: 6px; border: 0; }
QStatusBar { background: #15181d; color: #c5ccd4; }
QSlider::groove:horizontal { height: 6px; background: #3a414c; border-radius: 3px; }
QSlider::handle:horizontal { width: 16px; margin: -6px 0; background: #2d6cdf; border-radius: 8px; }
QSlider::sub-page:horizontal { background: #2d6cdf; border-radius: 3px; }
.hit, span.hit { background: #f0c14b; color: #1c1f24; }
"""


class SongDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:
        return QSize(200, 64)

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        selected = bool(option.state & QStyle.State_Selected)
        painter.fillRect(option.rect, QColor("#243044") if selected else QColor("#12151a"))
        song = index.data(Qt.UserRole + 1)
        if song is None:
            painter.restore()
            return
        hit = song.hit
        title_spans = hit.title_spans if hit else []
        snippet = hit.snippet if hit else song.lyrics[:140]
        snippet_spans = hit.snippet_spans if hit else []
        title_font = QFont(option.font)
        title_font.setBold(True)
        painter.setFont(title_font)
        title_rect = option.rect.adjusted(8, 6, -8, 0)
        _draw_highlighted(painter, title_rect, song.title, title_spans, QColor("#e8eaed"))
        library_x = title_rect.left() + painter.fontMetrics().horizontalAdvance(song.title) + 8
        painter.setPen(QColor("#9aa3ad"))
        painter.setFont(option.font)
        painter.drawText(library_x, title_rect.top() + painter.fontMetrics().ascent(), song.document.library)
        snippet_rect = option.rect.adjusted(8, 30, -8, -4)
        _draw_highlighted(painter, snippet_rect, snippet.replace("\n", " "), snippet_spans, QColor("#d5dbe3"))
        painter.restore()


def _draw_highlighted(painter: QPainter, rect: QRect, text: str, spans: list[Span], color: QColor) -> None:
    metrics = painter.fontMetrics()
    painter.save()
    painter.setClipRect(rect)
    x = rect.left()
    baseline = rect.top() + metrics.ascent()
    cursor = 0
    for span in spans:
        start = max(0, min(len(text), span.start))
        end = max(start, min(len(text), span.end))
        if start > cursor:
            painter.setPen(color)
            chunk = text[cursor:start]
            painter.drawText(x, baseline, chunk)
            x += metrics.horizontalAdvance(chunk)
        marked = text[start:end]
        width = metrics.horizontalAdvance(marked)
        painter.fillRect(x, rect.top(), width, metrics.height(), QColor("#f0c14b"))
        painter.setPen(QColor("#1c1f24"))
        painter.drawText(x, baseline, marked)
        x += width
        cursor = end
    if cursor < len(text):
        painter.setPen(color)
        painter.drawText(x, baseline, text[cursor:])
    painter.restore()


class SongList(QListWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setDragEnabled(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setSpacing(4)

    def startDrag(self, _actions) -> None:
        item = self.currentItem()
        if item is None:
            return
        path = item.data(Qt.UserRole)
        if not path:
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        mime.setText(str(path))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)


class ScanWorker(QThread):
    finished_index = Signal(object)
    progress = Signal(int, int)

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root

    def run(self) -> None:
        index = LibraryIndex(self.root)
        index.scan(progress=self.progress.emit)
        self.finished_index.emit(index)


PREVIEW_ROWS = 1500


class PreviewWorker(QThread):
    progress = Signal(int, int)
    finished_preview = Signal(object)

    def __init__(self, index: LibraryIndex, spec: EditSpec, songs: list[IndexedSong]) -> None:
        super().__init__()
        self.index = index
        self.spec = spec
        self.songs = songs

    def run(self) -> None:
        try:
            preview = self.index.preview(self.spec, self.songs, progress=self.progress.emit)
        except Exception as exc:
            preview = PreviewResult(error=f"Preview stopped: {exc}")
        self.finished_preview.emit(preview)


class ApplyWorker(QThread):
    progress = Signal(int, int)
    finished_apply = Signal(object)

    def __init__(self, index: LibraryIndex, preview, backup: Path) -> None:
        super().__init__()
        self.index = index
        self.preview = preview
        self.backup = backup

    def run(self) -> None:
        try:
            failures = self.index.apply_preview(self.preview, self.backup, progress=self.progress.emit)
        except Exception as exc:
            failures = [f"Save stopped: {exc}"]
        self.finished_apply.emit(failures)


class MassEditDialog(QDialog):
    def __init__(self, parent: "MainWindow") -> None:
        super().__init__(parent)
        self.main = parent
        self.preview = None
        self._worker: QThread | None = None
        self._backup: Path | None = None
        self.setWindowTitle("Mass corrections")
        self.resize(980, 680)
        layout = QVBoxLayout(self)

        presets = QHBoxLayout()
        self.trim = QCheckBox("Trim spaces at the start and end of each line")
        self.romanian = QCheckBox("Replace old Romanian diacritics with ș ț Ș Ț")
        self.collapse = QCheckBox("Collapse repeated spaces")
        presets.addWidget(self.trim)
        presets.addWidget(self.romanian)
        presets.addWidget(self.collapse)
        layout.addLayout(presets)
        self.brackets = QCheckBox("Fix repetition marks /: and :/ (spaces inside, after /:, or before :/)")
        layout.addWidget(self.brackets)
        self.punctuation = QCheckBox(
            "Fix punctuation spacing (no space before , . ; : ! ? and a space after)"
        )
        layout.addWidget(self.punctuation)

        form = QFormLayout()
        self.find = QLineEdit()
        self.replace = QLineEdit()
        self.regex = QCheckBox("Regular expression")
        self.case = QCheckBox("Match case")
        self.word = QCheckBox("Whole word")
        self.scope = QComboBox()
        self.scope.addItems(["Entire library", "Current search results", "Selected song"])
        form.addRow("Find", self.find)
        form.addRow("Replace with", self.replace)
        form.addRow("", self.regex)
        form.addRow("", self.case)
        form.addRow("", self.word)
        form.addRow("Apply to", self.scope)
        layout.addLayout(form)

        self.summary = QLabel("Preview the changes before anything is written.")
        self.summary.setObjectName("muted")
        layout.addWidget(self.summary)
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Song", "Group", "Before", "After"])
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        layout.addWidget(self.table)

        for widget in (
            self.trim,
            self.romanian,
            self.collapse,
            self.brackets,
            self.punctuation,
            self.regex,
            self.case,
            self.word,
        ):
            widget.toggled.connect(self.invalidate_preview)
        self.find.textChanged.connect(self.invalidate_preview)
        self.replace.textChanged.connect(self.invalidate_preview)
        self.scope.currentIndexChanged.connect(self.invalidate_preview)

        buttons = QHBoxLayout()
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.run_preview)
        self.apply_button = QPushButton("Apply changes")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply_changes)
        self.close_button = QPushButton("Close")
        self.close_button.setObjectName("secondary")
        self.close_button.clicked.connect(self.reject)
        buttons.addWidget(self.preview_button)
        buttons.addWidget(self.apply_button)
        buttons.addStretch()
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    def invalidate_preview(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self.preview = None
        self.apply_button.setEnabled(False)
        self.table.setRowCount(0)
        self.summary.setText("Preview the changes before anything is written.")
        self.progress.hide()

    def spec(self) -> EditSpec:
        return EditSpec(
            find=self.find.text(),
            replace=self.replace.text(),
            regex=self.regex.isChecked(),
            case_sensitive=self.case.isChecked(),
            trim_lines=self.trim.isChecked(),
            modern_romanian=self.romanian.isChecked(),
            collapse_spaces=self.collapse.isChecked(),
            repeat_brackets=self.brackets.isChecked(),
            tidy_punctuation=self.punctuation.isChecked(),
            whole_word=self.word.isChecked(),
        )

    def scoped_songs(self) -> list[IndexedSong]:
        choice = self.scope.currentText()
        if choice == "Current search results":
            return list(self.main.visible_songs)
        if choice == "Selected song":
            song = self.main.selected_song()
            return [song] if song else []
        return list(self.main.index.songs)

    def run_preview(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._set_busy(True, "Checking songs...")
        worker = PreviewWorker(self.main.index, self.spec(), self.scoped_songs())
        worker.progress.connect(self._show_progress)
        worker.finished_preview.connect(self._preview_finished)
        self._worker = worker
        worker.start()

    def wait_for_work(self) -> None:
        if self._worker is not None:
            self._worker.wait()
            QApplication.processEvents()

    def _preview_finished(self, preview) -> None:
        self._worker = None
        self.preview = preview
        self.table.setRowCount(0)
        if preview.error:
            self._set_busy(False)
            self.summary.setText(preview.error)
            self.apply_button.setEnabled(False)
            return
        shown = preview.changes[:PREVIEW_ROWS]
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(shown))
        for row, change in enumerate(shown):
            values = [change.song_title, change.group or "—", change.before, change.after]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setFlags(item.flags() ^ Qt.ItemIsEditable)
                self.table.setItem(row, column, item)
        self.table.setUpdatesEnabled(True)
        extra = ""
        if len(preview.changes) > len(shown):
            extra = f" Showing the first {len(shown)}."
        self.summary.setText(
            f"{len(preview.changes)} text boxes in {preview.songs_touched} songs would change. "
            f"Nothing has been written yet.{extra}"
        )
        self._set_busy(False)
        self.apply_button.setEnabled(bool(preview.changes))

    def apply_changes(self) -> None:
        if self.preview is None or not self.preview.changes:
            return
        if self._worker is not None and self._worker.isRunning():
            return
        answer = QMessageBox.question(
            self,
            "Apply corrections",
            f"Write {len(self.preview.changes)} text changes to {self.preview.songs_touched} song files?\n\n"
            "A backup of each changed file is saved first. Close ProPresenter before applying, "
            "then reopen the library so it reloads the songs.",
        )
        if answer != QMessageBox.Yes:
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self._backup = app_data_dir() / "backups" / stamp
        self._set_busy(True, "Saving songs...")
        worker = ApplyWorker(self.main.index, self.preview, self._backup)
        worker.progress.connect(self._show_progress)
        worker.finished_apply.connect(self._apply_finished)
        self._worker = worker
        worker.start()

    def _apply_finished(self, failures: list[str]) -> None:
        self._worker = None
        backup = self._backup
        self.main.reload_library()
        self._set_busy(False)
        if failures:
            QMessageBox.warning(self, "Some files were not saved", "\n".join(failures))
        else:
            QMessageBox.information(self, "Corrections saved", f"Backups are in:\n{backup}")
        self.preview = None
        self.apply_button.setEnabled(False)
        self.run_preview()

    def _show_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        self.progress.setFormat(f"{done} / {total}")

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.preview_button.setEnabled(not busy)
        self.apply_button.setEnabled(False if busy else bool(self.preview and self.preview.changes and not self.preview.error))
        self.close_button.setEnabled(not busy)
        self.progress.setVisible(busy)
        if busy:
            self.progress.setRange(0, 0)
            self.summary.setText(message)

    def reject(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        super().reject()


class MainWindow(QMainWindow):
    def __init__(self, library: Path | None = None, playlists: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Refrain")
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(min(1280, available.width() - 40), min(800, available.height() - 40))
            self.move(available.x() + 20, available.y() + 20)
        else:
            self.resize(1100, 720)
        self.library_root = library or default_libraries_dir()
        self.playlist_root = playlists or default_playlists_dir()
        self.index = LibraryIndex(self.library_root)
        self.visible_songs: list[IndexedSong] = []
        self.playlists: list[PlaylistFile] = []
        self.api = ProPresenterApi()
        self._scanner: ScanWorker | None = None
        self._build()
        self.reload_library()

    def _build(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)

        top = QHBoxLayout()
        self.library_label = QLabel()
        self.library_label.setObjectName("muted")
        open_button = QPushButton("Open library")
        open_button.setObjectName("secondary")
        open_button.clicked.connect(self.choose_library)
        rescan = QPushButton("Rescan")
        rescan.setObjectName("secondary")
        rescan.clicked.connect(self.reload_library)
        mass = QPushButton("Mass corrections")
        mass.clicked.connect(self.open_mass_edit)
        top.addWidget(self.library_label, 1)
        top.addWidget(open_button)
        top.addWidget(rescan)
        top.addWidget(mass)
        layout.addLayout(top)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search titles and lyrics. Diacritics and symbols are ignored.")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._schedule_search)
        layout.addWidget(self.search)

        weight_row = QHBoxLayout()
        weight_row.addWidget(QLabel("Title priority"))
        lyrics_label = QLabel("Lyrics")
        lyrics_label.setObjectName("muted")
        titles_label = QLabel("Titles")
        titles_label.setObjectName("muted")
        self.title_weight = QSlider(Qt.Horizontal)
        self.title_weight.setRange(0, 100)
        self.title_weight.setValue(load_title_weight(DEFAULT_TITLE_WEIGHT))
        self.title_weight.setToolTip("Raise this to put songs whose titles match the search above songs that match only in the lyrics.")
        self.title_weight.valueChanged.connect(self._title_weight_changed)
        self.title_weight_label = QLabel()
        self.title_weight_label.setObjectName("muted")
        self.title_weight_label.setMinimumWidth(36)
        weight_row.addWidget(lyrics_label)
        weight_row.addWidget(self.title_weight, 1)
        weight_row.addWidget(titles_label)
        weight_row.addWidget(self.title_weight_label)
        layout.addLayout(weight_row)
        self._refresh_title_weight_label()

        splitter = QSplitter()
        self.results = SongList()
        self.results.setUniformItemSizes(True)
        self.results.setItemDelegate(SongDelegate(self.results))
        self.results.currentItemChanged.connect(self.show_selected)
        self.results.itemDoubleClicked.connect(lambda _item: self.reveal_selected())
        splitter.addWidget(self.results)

        self.viewer = QTextBrowser()
        self.viewer.setOpenExternalLinks(False)
        splitter.addWidget(self.viewer)

        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.addWidget(QLabel("Playlist"))
        self.playlist_box = QComboBox()
        self.playlist_box.currentIndexChanged.connect(self.show_playlist)
        side_layout.addWidget(self.playlist_box)
        self.connection = QLabel()
        self.connection.setObjectName("muted")
        self.connection.setWordWrap(True)
        side_layout.addWidget(self.connection)
        add_button = QPushButton("Add selected song")
        add_button.clicked.connect(self.add_selected_to_playlist)
        side_layout.addWidget(add_button)
        hint = QLabel(
            "Double-click a song to show its file in Explorer. "
            "Drag a song onto a ProPresenter playlist to add it. "
            "If ProPresenter asks about files that already exist, choose Use Existing."
        )
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        side_layout.addWidget(hint)
        self.playlist_view = QListWidget()
        self.playlist_view.setAcceptDrops(True)
        self.playlist_view.dragEnterEvent = self._playlist_drag_enter  # type: ignore[method-assign]
        self.playlist_view.dropEvent = self._playlist_drop  # type: ignore[method-assign]
        side_layout.addWidget(self.playlist_view, 1)
        port_row = QHBoxLayout()
        port_row.addWidget(QLabel("API port"))
        self.port = QLineEdit(str(self._startup_port()))
        self.port.setMaximumWidth(80)
        self.port.editingFinished.connect(self.refresh_playlists)
        port_row.addWidget(self.port)
        port_row.addStretch()
        side_layout.addLayout(port_row)
        splitter.addWidget(side)
        splitter.setSizes([360, 620, 280])
        layout.addWidget(splitter, 1)

        self.status = QStatusBar()
        self.setStatusBar(self.status)

        find_action = QAction(self)
        find_action.setShortcut(QKeySequence.Find)
        find_action.triggered.connect(self.search.setFocus)
        self.addAction(find_action)

        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(120)
        self.search_timer.timeout.connect(self.run_search)
        self._keep_search_selection = False

    def _schedule_search(self) -> None:
        self._keep_search_selection = False
        self.search_timer.start()

    def _title_weight_changed(self, value: int) -> None:
        save_title_weight(value)
        self._refresh_title_weight_label()
        self._keep_search_selection = True
        self.search_timer.start()

    def _refresh_title_weight_label(self) -> None:
        self.title_weight_label.setText(str(self.title_weight.value()))

    def choose_library(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose the ProPresenter Libraries folder", str(self.library_root))
        if not chosen:
            return
        self.library_root = Path(chosen)
        parent = self.library_root.parent
        if (parent / "Playlists").is_dir():
            self.playlist_root = parent / "Playlists"
        self.reload_library()

    def reload_library(self) -> None:
        self.library_label.setText(str(self.library_root))
        if self._scanner is not None and self._scanner.isRunning():
            return
        self.status.showMessage("Scanning library...")
        self._scanner = ScanWorker(self.library_root)
        self._scanner.progress.connect(self._scan_progress)
        self._scanner.finished_index.connect(self._scan_finished)
        self._scanner.start()

    def wait_for_scan(self) -> None:
        if self._scanner is not None:
            self._scanner.wait()
            QApplication.processEvents()

    def _scan_progress(self, done: int, total: int) -> None:
        self.status.showMessage(f"Scanning library... {done}/{total}")

    def _scan_finished(self, index: LibraryIndex) -> None:
        self.index = index
        self.refresh_playlists()
        self.run_search()
        extra = f"  {len(self.index.errors)} files could not be read." if self.index.errors else ""
        self.status.showMessage(f"{len(self.index.songs)} songs indexed.{extra}")

    def _startup_port(self) -> int:
        detected = read_propresenter_api_port(self.library_root)
        if detected is not None:
            return detected
        return load_api_port()

    def refresh_playlists(self) -> None:
        try:
            port = int(self.port.text().strip() or str(load_api_port()))
        except ValueError:
            port = load_api_port()
            self.port.setText(str(port))
        if 1 <= port <= 65535:
            save_api_port(port)
        self.api = ProPresenterApi(port=port)
        self.playlists = list_playlists(self.playlist_root)
        previous = self.playlist_box.currentData()
        self.playlist_box.blockSignals(True)
        self.playlist_box.clear()
        if self.api.available():
            self.connection.setText(f"ProPresenter is reachable on port {port}. Songs are added through ProPresenter.")
            for playlist in self.api.playlists():
                self.playlist_box.addItem(playlist.name, ("api", playlist.uuid, playlist.name))
        else:
            self.connection.setText(
                "ProPresenter network API is off. Turn on Network in ProPresenter Settings to add a song "
                "without importing the file again. Double-click still shows the song file in Explorer."
            )
            for playlist in self.playlists:
                if playlist.kind == "presentation":
                    self.playlist_box.addItem(playlist.name, ("file", str(playlist.path), playlist.name))
        if previous:
            for index in range(self.playlist_box.count()):
                if self.playlist_box.itemData(index) == previous:
                    self.playlist_box.setCurrentIndex(index)
                    break
        self.playlist_box.blockSignals(False)
        self.show_playlist()

    def run_search(self) -> None:
        query = self.search.text()
        selected = self.selected_song() if self._keep_search_selection else None
        selected_path = str(selected.path) if selected is not None else ""
        self._keep_search_selection = False
        self.visible_songs = self.index.search(query, self.title_weight.value())
        self.results.setUpdatesEnabled(False)
        self.results.clear()
        for song in self.visible_songs:
            item = QListWidgetItem(song.title)
            item.setData(Qt.UserRole, str(song.path))
            item.setData(Qt.UserRole + 1, song)
            item.setSizeHint(QSize(200, 64))
            self.results.addItem(item)
        self.results.setUpdatesEnabled(True)
        count = len(self.visible_songs)
        noun = "song" if count == 1 else "songs"
        self.status.showMessage(f"{count} {noun} shown.")
        if self.visible_songs:
            row = 0
            if selected_path:
                for index, song in enumerate(self.visible_songs):
                    if str(song.path) == selected_path:
                        row = index
                        break
            self.results.setCurrentRow(row)
        else:
            self.viewer.setHtml("<p>No songs match this search.</p>")

    def _result_html(self, song: IndexedSong, query: str) -> str:
        hit = song.hit
        title = song.title
        title_html = highlight_html(title, hit.title_spans if hit and query.strip() else [])
        snippet = hit.snippet if hit else song.lyrics[:140]
        snippet_html = highlight_html(snippet, hit.snippet_spans if hit and query.strip() else [])
        library = song.document.library
        return (
            f"<div><b>{title_html}</b> <span style='color:#9aa3ad'>{_escape(library)}</span>"
            f"<div style='color:#d5dbe3; margin-top:4px'>{snippet_html}</div></div>"
        )

    def selected_song(self) -> IndexedSong | None:
        row = self.results.currentRow()
        if row < 0 or row >= len(self.visible_songs):
            return None
        return self.visible_songs[row]

    def show_selected(self) -> None:
        song = self.selected_song()
        if song is None:
            return
        query = self.search.text().strip()
        parts = [
            "<style>span.hit{background:#f0c14b;color:#1c1f24;padding:0 1px;} "
            "h2{margin-bottom:4px;} .group{color:#8ab4f8;margin-top:14px;} "
            ".meta{color:#9aa3ad;}</style>"
        ]
        title_spans = find_spans(song.title, query) if query else []
        parts.append(f"<h2>{highlight_html(song.title, title_spans)}</h2>")
        parts.append(f"<div class='meta'>{_escape(str(song.path)).replace(chr(92), '/')}</div>")
        current_group = None
        for slide in song.document.slides:
            if slide.group != current_group:
                current_group = slide.group
                if current_group:
                    parts.append(f"<div class='group'>{_escape(current_group)}</div>")
            spans = find_spans(slide.text, query) if query else []
            if query and not spans:
                for token in query.split():
                    spans.extend(find_spans(slide.text, token))
            body = highlight_html(slide.text, spans) if slide.text else "<i>Empty text</i>"
            parts.append(f"<p>{body}</p>")
        self.viewer.setHtml("".join(parts))

    def show_playlist(self) -> None:
        self.playlist_view.clear()
        data = self.playlist_box.currentData()
        if not data:
            return
        kind, ident, _name = data
        if kind == "file":
            for playlist in self.playlists:
                if str(playlist.path) == ident:
                    self._show_playlist_names([entry.name for entry in playlist.entries])
                    return
            return
        try:
            names = self.api.playlist_item_names(ident)
        except OSError:
            self.playlist_view.addItem("The playlist could not be read.")
            return
        self._show_playlist_names(names)

    def _show_playlist_names(self, names: list[str]) -> None:
        if not names:
            self.playlist_view.addItem("This playlist is empty.")
            return
        for name in names:
            self.playlist_view.addItem(name)

    def reveal_selected(self) -> None:
        song = self.selected_song()
        if song is None:
            return
        reveal_in_explorer(song.path)
        self.status.showMessage(f"Showing {song.path.name} in Explorer.")

    def add_selected_to_playlist(self) -> None:
        song = self.selected_song()
        if song is None:
            return
        self.add_song(song)

    def add_song(self, song: IndexedSong) -> None:
        data = self.playlist_box.currentData()
        if not data:
            QMessageBox.information(
                self,
                "No playlist",
                "Turn on Network in ProPresenter Settings, then choose a playlist.",
            )
            return
        kind, ident, name = data
        if kind != "api":
            QMessageBox.information(
                self,
                "ProPresenter network API is off",
                "Adding a song by rewriting playlist files can replace playlists. "
                "Turn on Network in ProPresenter Settings and try again.",
            )
            return
        try:
            paths = {
                indexed.document.uuid: indexed.path
                for indexed in self.index.songs
                if indexed.document.uuid
            }
            self.api.add_song(ident, song.document.uuid, song.title, song.path, paths)
        except Exception as exc:
            QMessageBox.warning(self, "Could not add song", str(exc))
            return
        self.show_playlist()
        self.status.showMessage(f"Added {song.title} to {name}.")

    def _playlist_drag_enter(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            event.ignore()

    def _playlist_drop(self, event) -> None:
        path_text = ""
        if event.mimeData().hasUrls():
            path_text = event.mimeData().urls()[0].toLocalFile()
        elif event.mimeData().hasText():
            path_text = event.mimeData().text()
        for song in self.index.songs:
            if str(song.path) == path_text:
                self.add_song(song)
                event.acceptProposedAction()
                return
        event.ignore()

    def open_mass_edit(self) -> None:
        dialog = MassEditDialog(self)
        dialog.exec()


def reveal_in_explorer(path: Path) -> None:
    target = str(path.resolve())
    subprocess.Popen(f'explorer /select,"{target}"')


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def run(library: Path | None = None, playlists: Path | None = None) -> int:
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("Refrain")
    app.setApplicationDisplayName("Refrain")
    app.setStyleSheet(STYLE)
    window = MainWindow(library, playlists)
    window.show()
    return app.exec()
