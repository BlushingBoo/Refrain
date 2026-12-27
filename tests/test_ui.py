import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pplib.sample import write_sample_library
from pplib.ui_main import MainWindow, MassEditDialog


def test_window_search_and_preview(tmp_path: Path):
    write_sample_library(tmp_path)
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "Libraries", tmp_path / "Playlists")
    window.wait_for_scan()
    window.search.setText("mare")
    window.run_search()
    assert window.results.count() == 1
    assert "Mare" in window.viewer.toPlainText()
    assert window.playlist_box.count() == 0
    assert window.windowTitle() == "Refrain"
    dialog = MassEditDialog(window)
    assert dialog.punctuation.text().startswith("Fix punctuation spacing")
    dialog.punctuation.setChecked(True)
    assert dialog.spec().tidy_punctuation
    dialog.close()
    window.close()
    del app
