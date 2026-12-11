"""Choose which of a run's data to export, and see what each file will look like.

The figure export's counterpart (:mod:`meanap.gui.export_dialog`), for the
other thing people want from a run they were sent: the numbers, to analyse
themselves. Data kinds by section on one side, recordings on the other, the
format, and — what the figure page has no need of — a description of the
file each choice writes, for the format chosen, so nobody has to open the
result to find out what its columns are. Those descriptions are the ones the
export writes into its README (:attr:`meanap.pipeline.data_export.DataItem.formats`).
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
    QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QRadioButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from meanap.gui.export_dialog import _all_none
from meanap.pipeline.data_export import (
    FORMATS, SECTIONS, SINGLE_FILE, SPIKES, STIMULATION, DataCatalogue, DataItem, npz_path,
)

__all__ = ["DataExportDialog", "export_data_interactively"]

_CHECKED, _UNCHECKED = Qt.CheckState.Checked, Qt.CheckState.Unchecked

#: Ticked when the page opens: what people ask for. Tables and matrices are a
#: click away, and a run without spikes (CAT-NAP) starts with its tables ticked.
_DEFAULT_SECTIONS = (SPIKES, STIMULATION)


class DataExportDialog(QDialog):
    """The data, recordings, format and folder of a data export."""

    def __init__(self, cat: DataCatalogue, dest: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export data")
        self.resize(900, 640)
        self._cat = cat
        self.dest = Path(dest)

        layout = QVBoxLayout(self)
        intro = QLabel("Choose the data to write out as plain files for your own analysis. "
                       "Spikes and stimuli are listed by electrode ID, in seconds from the "
                       "start of each recording. A folder export gets a README.md describing "
                       "every file in it; a .npz carries the same as its README entry.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        lists = QHBoxLayout()
        data_column = QVBoxLayout()
        data_column.addWidget(_all_none("Data", lambda: self._set_items(True),
                                        lambda: self._set_items(False)))
        self.items = QTreeWidget()
        self.items.setHeaderHidden(True)
        self._sections: dict[str, QTreeWidgetItem] = {}
        defaults = _DEFAULT_SECTIONS if any(
            i.section in _DEFAULT_SECTIONS for i in cat.items) else SECTIONS
        for section in SECTIONS:
            chosen = [i for i in cat.items if i.section == section]
            if not chosen:
                continue
            parent_item = QTreeWidgetItem(self.items, [section])
            parent_item.setFlags(parent_item.flags() | Qt.ItemFlag.ItemIsAutoTristate
                                 | Qt.ItemFlag.ItemIsUserCheckable)
            parent_item.setExpanded(section != "Results tables" or section in defaults)
            self._sections[section] = parent_item
            for data in chosen:
                item = QTreeWidgetItem(parent_item, [data.title])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setData(0, Qt.ItemDataRole.UserRole, data.key)
                item.setToolTip(0, data.summary)
                item.setCheckState(0, _CHECKED if section in defaults else _UNCHECKED)
        data_column.addWidget(self.items)
        lists.addLayout(data_column, 3)

        recordings_column = QVBoxLayout()
        recordings_column.addWidget(_all_none("Recordings", lambda: self._set_recordings(True),
                                              lambda: self._set_recordings(False)))
        self.recordings = QListWidget()
        for name in cat.recordings:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(_CHECKED)
            self.recordings.addItem(item)
        recordings_column.addWidget(self.recordings)
        lists.addLayout(recordings_column, 2)
        layout.addLayout(lists, 1)

        # What the highlighted item writes, in the format chosen.
        self.description = QLabel()
        self.description.setObjectName("dataDescription")
        self.description.setTextFormat(Qt.TextFormat.MarkdownText)
        self.description.setWordWrap(True)
        self.description.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.description.setMinimumHeight(96)
        self.description.setStyleSheet(
            "QLabel#dataDescription { border: 1px solid palette(mid); border-radius: 6px;"
            " padding: 8px; }")
        layout.addWidget(self.description)

        format_row = QHBoxLayout()
        format_row.addWidget(QLabel("<b>Format</b>"))
        self._formats = QButtonGroup(self)
        for i, (fmt, text) in enumerate(FORMATS):
            button = QRadioButton(text)
            button.setProperty("fmt", fmt)
            button.setChecked(i == 0)
            self._formats.addButton(button)
            format_row.addWidget(button)
        format_row.addStretch(1)
        layout.addLayout(format_row)

        dest_row = QHBoxLayout()
        dest_row.addWidget(QLabel("<b>Into</b>"))
        self.dest_label = QLabel()
        self.dest_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dest_row.addWidget(self.dest_label, 1)
        change = QPushButton("Change…")
        change.clicked.connect(self._choose_dest)
        dest_row.addWidget(change)
        layout.addLayout(dest_row)

        self.summary = QLabel()
        layout.addWidget(self.summary)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.export_button = self.buttons.addButton(
            "Export", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.items.itemChanged.connect(lambda *_: self._update())
        self.items.currentItemChanged.connect(lambda *_: self._describe())
        self.recordings.itemChanged.connect(lambda *_: self._update())
        self._formats.buttonToggled.connect(lambda *_: (self._describe(), self._show_dest()))
        first = next((s.child(0) for s in self._sections.values() if s.childCount()), None)
        if first is not None:
            self.items.setCurrentItem(first)
        self._update()
        self._describe()
        self._show_dest()

    # ── choosing ─────────────────────────────────────────────────────────────

    def _set_items(self, on: bool) -> None:
        for section in self._sections.values():
            section.setCheckState(0, _CHECKED if on else _UNCHECKED)

    def _set_recordings(self, on: bool) -> None:
        for i in range(self.recordings.count()):
            self.recordings.item(i).setCheckState(_CHECKED if on else _UNCHECKED)

    def _choose_dest(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Export into", str(self.dest.parent))
        if folder:
            self.dest = Path(folder) / self.dest.name
            self._show_dest()

    def output_path(self) -> Path:
        """The folder, or for a single-file format the file, the export writes."""
        return npz_path(self.dest) if self.fmt() in SINGLE_FILE else self.dest

    def _show_dest(self) -> None:
        self.dest_label.setText(str(self.output_path()))

    # ── what was chosen ──────────────────────────────────────────────────────

    def chosen_keys(self) -> list[str]:
        out = []
        for section in self._sections.values():
            for i in range(section.childCount()):
                child = section.child(i)
                if child.checkState(0) == _CHECKED:
                    out.append(child.data(0, Qt.ItemDataRole.UserRole))
        return out

    def chosen_recordings(self) -> list[str]:
        return [self.recordings.item(i).text() for i in range(self.recordings.count())
                if self.recordings.item(i).checkState() == _CHECKED]

    def fmt(self) -> str:
        return self._formats.checkedButton().property("fmt")

    def _current(self) -> DataItem | None:
        item = self.items.currentItem()
        key = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        return self._cat.item(key) if key else None

    def _describe(self) -> None:
        data = self._current()
        if data is None:
            self.description.setText("Choose an item to see the file it writes.")
            return
        fmt = self.fmt()
        where = ("" if not data.per_recording else
                 f"\n\nIn {len(data.recordings)} of {len(self._cat.recordings)} recordings."
                 if len(data.recordings) != len(self._cat.recordings) else "")
        self.description.setText(f"**{data.title}** — {data.summary}\n\n"
                                 f"{data.formats[fmt]}{where}")

    def _update(self) -> None:
        keys, recordings = self.chosen_keys(), set(self.chosen_recordings())
        items = [self._cat.item(k) for k in keys]
        runs = [i for i in items if not i.per_recording]
        per_rec = [i for i in items if i.per_recording and set(i.recordings) & recordings]
        ok = bool(recordings) and bool(runs or per_rec)
        if ok:
            n = len(runs) + len(per_rec)
            self.summary.setText(f"{n} kind{'s' * (n != 1)} of data from "
                                 f"{len(recordings)} recording{'s' * (len(recordings) != 1)}")
        else:
            self.summary.setText("Nothing chosen to export.")
        self.export_button.setEnabled(ok)


def _open_folder(path: Path) -> None:
    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QDesktopServices

    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def export_data_interactively(source: Path | str, parent: QWidget | None = None):
    """Ask what to export from the bundle or folder *source*, then export it.

    Returns the :class:`~meanap.pipeline.data_export.DataExportResult`, or
    ``None`` if nothing was exported. Synchronous: a data export copies and
    reshapes a few megabytes, which takes a second or two.
    """
    from meanap.pipeline.bundle import is_bundle, open_bundle
    from meanap.pipeline.data_export import catalogue, default_data_dest, export_data

    source = Path(source)
    try:
        bundle = open_bundle(source) if is_bundle(source) else None
    except ValueError as e:
        QMessageBox.warning(parent, "Could not open the run", str(e))
        return None
    try:
        root = bundle.root if bundle is not None else source
        cat = catalogue(root)
        if not cat.items:
            QMessageBox.information(parent, "Nothing to export",
                                    f"{source.name} holds no spike times, stimulus times, "
                                    "tables or matrices to export.")
            return None
        dialog = DataExportDialog(cat, default_data_dest(source), parent)
        if not dialog.exec():
            return None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = export_data(root, dialog.dest, dialog.chosen_keys(),
                                 dialog.chosen_recordings(), fmt=dialog.fmt(),
                                 source_label=source.name)
        except Exception as e:                              # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(parent, "Export failed", str(e) or type(e).__name__)
            return None
        QApplication.restoreOverrideCursor()
    finally:
        if bundle is not None:
            bundle.close()

    box = QMessageBox(parent)
    box.setWindowTitle("Data exported")
    box.setIcon(QMessageBox.Icon.Information)
    single = result.dest.suffix == ".npz"
    box.setText(f"Written to {result.dest}" if single
                else f"{len(result.files)} files in {result.dest}")
    if result.skipped:
        box.setInformativeText("Not exported:\n" + "\n".join(
            f"{what}: {why}" for what, why in result.skipped[:10]))
    open_button = box.addButton("Open folder", QMessageBox.ButtonRole.AcceptRole)
    box.addButton(QMessageBox.StandardButton.Close)
    box.exec()
    if box.clickedButton() is open_button:
        _open_folder(result.dest.parent if single else result.dest)
    return result
