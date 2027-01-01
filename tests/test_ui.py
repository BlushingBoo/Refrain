import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pplib.sample import write_pro, write_sample_library
from pplib.ui_main import MainWindow, MassEditDialog


def test_window_search_and_preview(tmp_path: Path):
    write_sample_library(tmp_path)
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "Libraries", tmp_path / "Playlists")
    window.wait_for_scan()
    window.title_weight.setValue(70)
    window.search.setText("mare")
    window.run_search()
    assert window.results.count() == 1
    assert "Mare" in window.viewer.toPlainText()
    assert window.title_weight.value() == 70
    assert window.playlist_box.count() == 0
    assert window.windowTitle() == "Refrain"
    dialog = MassEditDialog(window)
    assert dialog.punctuation.text().startswith("Fix punctuation spacing")
    dialog.punctuation.setChecked(True)
    assert dialog.spec().tidy_punctuation
    dialog.trim.setChecked(True)
    dialog.run_preview()
    dialog.wait_for_work()
    assert dialog.preview is not None
    assert dialog.preview.error == ""
    assert dialog.preview.changes
    assert dialog.progress.isHidden()
    assert dialog.table.rowCount() == len(dialog.preview.changes)
    dialog.close()
    locked = window.index.songs[0].path
    handle = open(locked, "rb")
    try:
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        locked_dialog = MassEditDialog(window)
        locked_dialog.trim.setChecked(True)
        locked_dialog.run_preview()
        locked_dialog.wait_for_work()
        assert locked_dialog.preview is not None
        assert locked_dialog.preview.error == ""
        locked_dialog.close()
    finally:
        try:
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        handle.close()
    window.close()
    del app


def test_title_priority_slider_reorders_results(tmp_path: Path):
    libraries = tmp_path / "Libraries" / "Default"
    write_pro(libraries / "Mare.pro", "Mare Este Dumnezeu", [("Vers 1", "Alt text")])
    write_pro(
        libraries / "Cantec.pro",
        "Cantec",
        [("Vers 1", "mare mare mare mare mare mare mare mare")],
        "cccccccc-cccc-cccc-cccc-cccccccccccc",
    )
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "Libraries", tmp_path / "Playlists")
    window.wait_for_scan()
    window.search.setText("mare")
    window.title_weight.setValue(100)
    window.run_search()
    assert window.visible_songs[0].title == "Mare Este Dumnezeu"
    window.title_weight.setValue(0)
    window.run_search()
    assert window.visible_songs[0].title == "Cantec"
    window.title_weight.setValue(70)
    window.close()
    del app
