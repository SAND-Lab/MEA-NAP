"""The Stats & ML tab: analysing a finished run.

This step differs from every other tab in what it acts on. The pipeline tabs
configure a run over *raw recordings*; this one reads a run that already
finished — a folder or a ``.meanap`` bundle, this session's or one from last
year — so the first thing the panel does is name what it would analyse and
describe the design it found there.

That description is the point of the top box. Whether a comparison is worth
believing turns on how many *cultures* the recordings came from, not how many
recordings there are, and the culture count is derived from the recording names
by a heuristic (:func:`meanap.stats.dataset.derive_culture_ids`) that can be
wrong. Printing "378 recordings from 121 cultures" before anything runs lets
that be checked rather than assumed.
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from meanap.stats.subnetwork_suite import DEFAULT_PC_NULLS, pc_norm_cost

__all__ = ["StatsPanel"]

#: Preset effort levels. The step's cost is dominated by the permutation null
#: and the Shapley orderings, and both are accuracy-for-time trades, so they
#: are offered as one choice rather than as four spin boxes.
PRESETS = {
    "Quick look": dict(n_repeats=1, n_permutations=0, n_orderings=40,
                       importance_repeats=3, per_age_decoding=False,
                       shapley_orderings=20, shapley_max_features=10,
                       sweep_subsamples=5, mosaic_permutations=0,
                       subnetwork_permutations=200,
                       subnetwork_suite_shuffles=8),
    "Standard": dict(n_repeats=5, n_permutations=200, n_orderings=200,
                     importance_repeats=10, per_age_decoding=True,
                     shapley_orderings=100, shapley_max_features=15,
                     sweep_subsamples=20, mosaic_permutations=100,
                     subnetwork_permutations=1000,
                     subnetwork_suite_shuffles=20),
    "Thorough": dict(n_repeats=10, n_permutations=1000, n_orderings=500,
                     importance_repeats=20, per_age_decoding=True,
                     shapley_orderings=300, shapley_max_features=20,
                     sweep_subsamples=40, mosaic_permutations=500,
                     subnetwork_permutations=2000,
                     subnetwork_suite_shuffles=50),
}


def _duration(seconds: float) -> str:
    """A rough running time, in the unit that reads best."""
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def has_adjacency(source: Path) -> bool:
    """Whether *source* carries the per-recording matrices the sweep needs.

    Every other analysis reads the metric CSVs, which any finished run has.
    The sweep reads ``ExperimentMatFiles``, which an older run — or one whose
    output folder was pruned — may not, and finding that out after twenty
    minutes of other analyses would be a poor way to learn it.
    """
    from meanap.pipeline.resume import ADJM_SUFFIX, CATNAP_SUFFIX

    source = Path(source)
    if source.is_dir():
        folder = source / "ExperimentMatFiles"
        return folder.is_dir() and any(
            folder.glob(f"*{suffix}") for suffix in (CATNAP_SUFFIX, ADJM_SUFFIX))
    try:
        import zipfile

        with zipfile.ZipFile(source) as archive:
            return any(name.startswith("ExperimentMatFiles/")
                       and name.endswith((CATNAP_SUFFIX, ADJM_SUFFIX))
                       for name in archive.namelist())
    except (OSError, zipfile.BadZipFile):
        return False


class StatsPanel(QWidget):
    """Configure and run the statistics and machine-learning step."""

    run_requested = pyqtSignal()
    open_folder_requested = pyqtSignal()
    choose_source_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._source: Path | None = None
        self._dest: Path | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(self._build_source_box())
        layout.addWidget(self._build_analyses_box())
        layout.addWidget(self._build_subnetwork_box())
        layout.addWidget(self._build_run_box())
        layout.addWidget(self._build_log_box(), stretch=1)

        self.set_source(None)

    # ── construction ─────────────────────────────────────────────────────────

    def _build_source_box(self) -> QWidget:
        box = QGroupBox("Run to analyse")
        outer = QVBoxLayout(box)

        row = QHBoxLayout()
        self.choose_btn = QPushButton("📂  Choose run…")
        self.choose_btn.setFixedHeight(36)
        self.choose_btn.setObjectName("secondary")
        self.choose_btn.setToolTip(
            "Pick a finished run's output folder, or a .meanap bundle. "
            "Defaults to this session's run when there is one.")
        self.choose_btn.clicked.connect(self.choose_source_requested)
        row.addWidget(self.choose_btn)
        row.addStretch(1)
        outer.addLayout(row)

        self.source_label = QLabel()
        self.source_label.setWordWrap(True)
        self.source_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.source_label.setStyleSheet("font-size: 11px; color: gray;")
        outer.addWidget(self.source_label)

        # The design summary: what the loader found, before anything is run.
        self.design_label = QLabel()
        self.design_label.setWordWrap(True)
        self.design_label.setStyleSheet("font-size: 11px;")
        outer.addWidget(self.design_label)
        return box

    def _build_analyses_box(self) -> QWidget:
        box = QGroupBox("Analyses")
        outer = QVBoxLayout(box)

        self.comparisons_cb = QCheckBox(
            "Compare groups and ages  (mixed models, per-age contrasts)")
        self.comparisons_cb.setChecked(True)
        self.comparisons_cb.setToolTip(
            "Per metric: an age slope and genotype contrasts from a mixed model "
            "with a random intercept per culture, group contrasts within each "
            "age, and paired age-to-age contrasts. All p-values FDR-corrected.")
        outer.addWidget(self.comparisons_cb)

        # Nested under the comparisons, because it refits their model.
        adjust = QVBoxLayout()
        adjust.setContentsMargins(24, 0, 0, 0)
        adjust.setSpacing(2)
        self.adjustment_cb = QCheckBox(
            "Hold covariates fixed  (does an effect survive firing rate?)")
        self.adjustment_cb.setChecked(True)
        self.adjustment_cb.setToolTip(
            "Refits each metric's age and genotype model with covariates added, "
            "and shows every effect beside the unadjusted one. An age effect on "
            "network density that vanishes once firing rate is in the model was "
            "carried by firing rate; one that holds is an effect beyond it.\n\n"
            "Read with care: when age and the covariate rise together, the model "
            "cannot fully separate them, and the figure flags it.")
        adjust.addWidget(self.adjustment_cb)
        sets_row = QHBoxLayout()
        sets_row.setContentsMargins(24, 0, 0, 0)
        self.adjust_sets: dict[str, QCheckBox] = {}
        from meanap.stats.adjustment import DEFAULT_SETS
        from meanap.stats.adjustment import PRESETS as ADJUSTMENT_PRESETS
        for key, (label, _roles) in ADJUSTMENT_PRESETS.items():
            tick = QCheckBox(label)
            tick.setChecked(key in DEFAULT_SETS)
            self.adjust_sets[key] = tick
            sets_row.addWidget(tick)
        sets_row.addStretch(1)
        adjust.addLayout(sets_row)
        custom_row = QHBoxLayout()
        custom_row.setContentsMargins(24, 0, 0, 0)
        custom_row.addWidget(QLabel("Also:"))
        self.adjust_custom = QLineEdit()
        self.adjust_custom.setPlaceholderText(
            "columns joined by +, sets by commas — e.g. FRmean+numActiveElec, ISImean")
        self.adjust_custom.setToolTip(
            "Any columns of the run's tables, as extra covariate sets. Columns "
            "joined by + go into one model together; commas separate sets. A "
            "column that is not a number (a plate, a batch) enters as a factor.")
        custom_row.addWidget(self.adjust_custom, 1)
        adjust.addLayout(custom_row)
        self.adjustment_cb.toggled.connect(self._on_adjustment_toggled)
        outer.addLayout(adjust)

        self.correlation_cb = QCheckBox(
            "Feature correlation structure  (clustered matrices, dimensionality)")
        self.correlation_cb.setChecked(True)
        self.correlation_cb.setToolTip(
            "How much of the metric set is measuring one thing: correlation "
            "matrices overall and per group × age, the redundant pairs, and the "
            "effective dimensionality of the feature space.")
        outer.addWidget(self.correlation_cb)

        self.decoding_cb = QCheckBox(
            "Decoding  (classify genotype or age from the features)")
        self.decoding_cb.setChecked(True)
        self.decoding_cb.setToolTip(
            "Cross-validated classification with whole cultures held out, so a "
            "culture never appears in both training and test. Includes a "
            "label-permutation null and held-out feature importance.")
        outer.addWidget(self.decoding_cb)

        # Nested under decoding, because that is what they attribute. Both
        # used to run unconditionally with no way to see or stop them, which
        # made a slow step slow for reasons the panel never mentioned.
        #
        # The nesting is done with a layout margin rather than by putting box
        # characters in the labels: at this font size a leading "└" renders as
        # an ambiguous mark that reads as a stray letter, and text should not
        # be doing layout's job in any case.
        nested = QVBoxLayout()
        nested.setContentsMargins(24, 0, 0, 0)
        nested.setSpacing(2)

        self.shapley_cb = QCheckBox(
            "per-age attribution  (which metrics carry the signal, and when)")
        self.shapley_cb.setChecked(True)
        self.shapley_cb.setToolTip(
            "Splits the decoding accuracy across features, separately within "
            "each age, and shows how those shares move with age. Adds a couple "
            "of minutes.")
        nested.addWidget(self.shapley_cb)

        self.families_cb = QCheckBox(
            "activity vs correlation strength vs network topology")
        self.families_cb.setChecked(True)
        self.families_cb.setToolTip(
            "The same split with whole families of features as the players, "
            "which answers whether an apparent difference in network "
            "organisation is more than a difference in firing and correlation. "
            "Exact and fast.")
        nested.addWidget(self.families_cb)
        outer.addLayout(nested)

        self.regression_cb = QCheckBox(
            "Variance attribution  (what explains age, and how much)")
        self.regression_cb.setChecked(True)
        self.regression_cb.setToolTip(
            "Predicts a continuous target from the features and partitions its "
            "R² across them, so each feature gets a share of explained variance "
            "rather than only a rank.")
        outer.addWidget(self.regression_cb)

        self.sweep_cb = QCheckBox(
            "Density sweep  (topology at matched density and network size)")
        self.sweep_cb.setChecked(False)
        self.sweep_cb.setToolTip(
            "Re-measures topology on networks thresholded to a common "
            "proportion of edges and subsampled to a common node count, so "
            "organisation can be compared without the connection density and "
            "network size that otherwise confound it.\n\n"
            "Needs the run's per-recording adjacency matrices, and is much "
            "slower than everything else here — tens of minutes on a few "
            "hundred recordings.")
        self.sweep_cb.toggled.connect(self._on_sweep_toggled)
        outer.addWidget(self.sweep_cb)

        self.measures_cb = QCheckBox(
            "Compare measures of activity  (does the measure change the answer?)")
        self.measures_cb.setChecked(True)
        self.measures_cb.setToolTip(
            "For a CAT-NAP run that analysed several measures of activity "
            "(calcium events, denoised trace, raw fluorescence, suite2p "
            "spikes): how far each metric moves when the measure changes, "
            "whether the recordings still rank the same way, and — the part "
            "that matters — whether the group and age effects survive the "
            "change.\n\n"
            "Free: it reads the per-measure results the analyses above already "
            "produced. A run with one measure has nothing to compare and skips "
            "it.")
        outer.addWidget(self.measures_cb)

        self.mosaic_cb = QCheckBox(
            "Cell types: Mecp2 mosaic  (is a deficit the cell's own, or the network's?)")
        self.mosaic_cb.setChecked(True)
        self.mosaic_cb.setToolTip(
            "For a CAT-NAP run with cell-type calls: in heterozygous cultures, "
            "compare Mecp2- cells with their Mecp2+ neighbours in the same "
            "network, and both with cells of the WT and KO cultures. A "
            "difference that survives between neighbours is cell-autonomous; "
            "one that does not belongs to the network.\n\n"
            "Run twice, on every labelled cell and on tracked cells only. "
            "Skipped automatically when the run has no calls or no mosaic "
            "group. A few minutes.")
        outer.addWidget(self.mosaic_cb)

        self.sweep_note = QLabel()
        self.sweep_note.setWordWrap(True)
        self.sweep_note.setStyleSheet(
            "font-size: 11px; color: gray; margin-left: 24px;")
        outer.addWidget(self.sweep_note)

        form = QFormLayout()
        form.setContentsMargins(0, 8, 0, 0)

        self.decode_target = QComboBox()
        self.decode_target.setEditable(False)
        self.decode_target.setToolTip(
            "What the classifier predicts. 'Automatic' uses genotype, or age "
            "when the run has only one genotype.")
        form.addRow("Classify:", self.decode_target)

        self.regress_target = QComboBox()
        self.regress_target.setEditable(False)
        self.regress_target.setToolTip(
            "What the regression predicts and partitions the variance of. "
            "Age by default; choosing a metric instead asks what explains "
            "that metric.")
        form.addRow("Explain:", self.regress_target)

        self.preset = QComboBox()
        self.preset.addItems(list(PRESETS))
        self.preset.setCurrentText("Standard")
        self.preset.setToolTip(
            "How much cross-validation and how many permutations. Quick look "
            "skips the permutation null entirely; Thorough is worth it when a "
            "p-value near 0.005 has to be resolved.\n\n"
            "Also sets the cell-type sub-networks' same-size shuffles (8, 20, "
            "50), which can then be changed below.")
        form.addRow("Effort:", self.preset)

        self.sweep_size = QComboBox()
        self.sweep_size.addItem("Automatic  (recommended)", "auto")
        self.sweep_size.addItem("Off — control density only", None)
        self.sweep_size.setToolTip(
            "Whether the sweep also reduces every network to a common node "
            "count. Automatic picks a low percentile of this run's own counts. "
            "Leaving it off controls density but not size, and size is often "
            "the larger confound — recordings whose networks differ in node "
            "count are still not comparable.")
        form.addRow("Match size:", self.sweep_size)

        self.splits = QSpinBox()
        self.splits.setRange(2, 20)
        self.splits.setValue(5)
        self.splits.setToolTip(
            "Cross-validation folds. Capped automatically at the number of "
            "cultures in the smallest class.")
        form.addRow("CV folds:", self.splits)

        outer.addLayout(form)
        return box

    def _build_subnetwork_box(self) -> QWidget:
        box = QGroupBox("Cell-type sub-networks")
        outer = QVBoxLayout(box)

        self.subnet_cb = QCheckBox(
            "Within and between cell types  (do cells prefer their own type?)")
        self.subnet_cb.setChecked(True)
        self.subnet_cb.setToolTip(
            "For a CAT-NAP run with cell-type calls: whether same-type pairs "
            "are more strongly connected than mixed pairs, beyond each cell's "
            "overall strength and, where cell positions are known, distance. "
            "Every marker with enough labelled cells is analysed, against "
            "label shuffles.\n\n"
            "Skipped automatically when the run has no calls. Under a minute.")
        outer.addWidget(self.subnet_cb)

        nested = QVBoxLayout()
        nested.setContentsMargins(24, 0, 0, 0)
        nested.setSpacing(2)
        self.suite_cb = QCheckBox(
            "MEA-NAP network metrics on each type's network  (is one type's network special?)")
        self.suite_cb.setChecked(True)
        self.suite_cb.setToolTip(
            "Recomputes step 4's network metrics (density, efficiency, "
            "clustering, small-worldness, modularity, participation, "
            "controllability) on the marker+ cells' network and on the "
            "marker- cells' network, and compares each with the same metric on "
            "random cell sets of the same sizes.\n\n"
            "Running time is proportional to the number of shuffles: every "
            "shuffle recomputes the metrics on two networks. About 2-4 minutes "
            "for 126 recordings at 20 shuffles on 16 cores.")
        nested.addWidget(self.suite_cb)

        pc_row = QVBoxLayout()
        pc_row.setContentsMargins(24, 0, 0, 0)
        self.pcnorm_cb = QCheckBox(
            "include the normalised participation coefficient  (slow on large dense networks)")
        self.pcnorm_cb.setChecked(False)
        self.pcnorm_cb.setToolTip(
            "Step 4's normalised participation coefficient, which compares "
            "each cell's spread of connections across modules with that in "
            "rewired null networks. Off by default because it is the one "
            "metric that needs null networks of its own, for every network it "
            "scores: the observed pair and every shuffle.\n\n"
            "Its cost is 2 × (shuffles + 1) × null networks per recording and "
            "marker. One null network takes one core about 0.1 s at 130 cells "
            "and 66% density, 1.2 s at 450 cells and 40% density, and 9 s at "
            "450 cells fully connected: it grows faster than the number of "
            "connections. The cores share the recordings.")
        pc_row.addWidget(self.pcnorm_cb)
        nested.addLayout(pc_row)
        outer.addLayout(nested)

        form = QFormLayout()
        form.setContentsMargins(0, 8, 0, 0)
        self.suite_shuffles = QSpinBox()
        self.suite_shuffles.setRange(2, 1000)
        self.suite_shuffles.setValue(PRESETS["Standard"]["subnetwork_suite_shuffles"])
        self.suite_shuffles.setToolTip(
            "Random cell sets, of the two types' sizes, that each recording's "
            "metrics are compared with. Running time grows in proportion: "
            "twice the shuffles, twice the time.\n\n"
            "20 separates a real difference from a size effect; more resolve "
            "smaller p-values within a recording, but the across-recording "
            "comparison rests on the number of cultures, not on this.")
        form.addRow("Same-size shuffles:", self.suite_shuffles)

        self.pc_nulls = QSpinBox()
        self.pc_nulls.setRange(5, 1000)
        self.pc_nulls.setValue(DEFAULT_PC_NULLS)
        self.pc_nulls.setToolTip(
            "Null networks per network for the normalised participation "
            "coefficient. Running time grows in proportion to this times the "
            "shuffles above.\n\n"
            "The result's random error shrinks with the square root: 4× the "
            "nulls halves it. At 20, a network's mean moves by about 0.002 "
            "between runs, against differences between cells of 0.14-0.20, "
            "which is enough here because only the network mean is used. Step 4 "
            "uses 100, because it reports every cell's value.")
        form.addRow("PC null networks:", self.pc_nulls)
        outer.addLayout(form)

        self.subnet_note = QLabel()
        self.subnet_note.setWordWrap(True)
        self.subnet_note.setStyleSheet("font-size: 11px; color: gray;")
        outer.addWidget(self.subnet_note)

        for widget in (self.subnet_cb, self.suite_cb, self.pcnorm_cb):
            widget.toggled.connect(self._refresh_subnetworks)
        for spin in (self.suite_shuffles, self.pc_nulls):
            spin.valueChanged.connect(self._refresh_subnetworks)
        self.preset.currentTextChanged.connect(self._on_preset_changed)
        self._refresh_subnetworks()
        return box

    def _on_preset_changed(self, name: str) -> None:
        shuffles = PRESETS.get(name, {}).get("subnetwork_suite_shuffles")
        if shuffles is not None:
            self.suite_shuffles.setValue(shuffles)

    def _refresh_subnetworks(self, *_args) -> None:
        on = self.subnet_cb.isChecked()
        suite = on and self.suite_cb.isChecked()
        pc = suite and self.pcnorm_cb.isChecked()
        self.suite_cb.setEnabled(on)
        self.pcnorm_cb.setEnabled(suite)
        self.suite_shuffles.setEnabled(suite)
        self.pc_nulls.setEnabled(pc)
        if not suite:
            self.subnet_note.setText("")
            return
        shuffles = self.suite_shuffles.value()
        scored = 2 * (shuffles + 1)
        text = (f"Each recording and marker: {scored} networks scored "
                f"(2 types × {shuffles + 1}, the observed pair and {shuffles} shuffles).")
        if pc:
            nulls = pc_norm_cost(shuffles, self.pc_nulls.value())
            text += (f" The normalised participation coefficient adds {nulls:,} null "
                     f"networks per recording and marker: about {_duration(nulls * 0.1)} "
                     f"of one core at 130 cells, {_duration(nulls * 1.2)} at 450 cells "
                     f"and 40% density, {_duration(nulls * 9)} at 450 cells fully "
                     f"connected (the types' networks are smaller than the whole).")
        self.subnet_note.setText(text)

    def _build_run_box(self) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)

        self.run_btn = QPushButton("📊  Run statistics")
        self.run_btn.setFixedHeight(40)
        self.run_btn.clicked.connect(self.run_requested)
        row.addWidget(self.run_btn)

        self.open_btn = QPushButton("📁  Open results folder")
        self.open_btn.setFixedHeight(40)
        self.open_btn.setObjectName("secondary")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self.open_folder_requested)
        row.addWidget(self.open_btn)
        row.addStretch(1)
        return box

    def _build_log_box(self) -> QWidget:
        box = QGroupBox("Progress")
        outer = QVBoxLayout(box)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setStyleSheet("font-family: monospace; font-size: 11px;")
        outer.addWidget(self.log)
        return box

    # ── state ────────────────────────────────────────────────────────────────

    def set_source(self, source: Path | None) -> None:
        """Point the panel at a run, and describe what it found there.

        Loading the tables to describe them is cheap next to analysing them
        (they are CSVs of a few hundred rows), and it is the only way to fill
        the target lists with the metrics this particular run actually has.
        """
        self._source = Path(source) if source else None
        self.run_btn.setEnabled(self._source is not None)

        if self._source is None:
            self.source_label.setText(
                "No run chosen. Finish a run, or pick an output folder or "
                ".meanap bundle above.")
            self.design_label.setText("")
            self.sweep_cb.setEnabled(False)
            self.sweep_cb.setChecked(False)
            self.sweep_size.setEnabled(False)
            # Say why rather than leaving a greyed box with no explanation:
            # a disabled control with no reason beside it reads as broken.
            self.sweep_note.setText(
                "Unavailable until a run is chosen — it reads the "
                "per-recording adjacency matrices, not the metric tables.")
            self._fill_targets(None)
            return

        self.source_label.setText(f"Analysing: {self._source}")
        available = has_adjacency(self._source)
        self.sweep_cb.setEnabled(available)
        if not available:
            self.sweep_cb.setChecked(False)
        self.sweep_size.setEnabled(available and self.sweep_cb.isChecked())
        self._refresh_sweep_note()
        try:
            from meanap.stats.dataset import load_dataset

            ds = load_dataset(self._source)
        except Exception as exc:
            self.design_label.setText(f"⚠  Cannot read this run: {exc}")
            self.run_btn.setEnabled(False)
            self._fill_targets(None)
            return

        design = ds.describe()
        repeated = design["n_cultures"] < design["n_recordings"]
        note = (
            f"{design['n_recordings']} recordings from {design['n_cultures']} "
            f"cultures (median {design['recordings_per_culture_median']:.0f} "
            f"per culture) · {design['n_metrics']} metrics · "
            f"groups: {', '.join(design['groups'])} · "
            f"ages: {', '.join(f'{a:g}' for a in design['ages'])}"
        )
        if not repeated:
            note += ("\n⚠  Every recording maps to its own culture. Either this "
                     "run is cross-sectional, or the recording names do not "
                     "encode the culture in a form this can read — in which "
                     "case repeated measurements will be treated as independent.")
        self.design_label.setText(note)
        self._fill_targets(ds)

    def _on_adjustment_toggled(self, checked: bool) -> None:
        for tick in self.adjust_sets.values():
            tick.setEnabled(checked)
        self.adjust_custom.setEnabled(checked)

    def adjustment_sets(self) -> tuple[str, ...]:
        """The covariate sets ticked, then any typed in."""
        chosen = [key for key, box in self.adjust_sets.items() if box.isChecked()]
        chosen += [part.strip() for part in self.adjust_custom.text().split(",")
                   if part.strip()]
        return tuple(chosen)

    def _on_sweep_toggled(self, checked: bool) -> None:
        # Also gated on the checkbox itself being available: a run with no
        # adjacency matrices must not offer to configure a sweep it cannot run.
        self.sweep_size.setEnabled(checked and self.sweep_cb.isEnabled())
        self._refresh_sweep_note()

    def _refresh_sweep_note(self) -> None:
        if not self.sweep_cb.isEnabled():
            self.sweep_note.setText(
                "Unavailable: this run has no ExperimentMatFiles, so the "
                "per-recording adjacency matrices the sweep needs are not "
                "there.")
        elif self.sweep_cb.isChecked():
            self.sweep_note.setText(
                "Slow — tens of minutes on a few hundred recordings, "
                "multiplied by the density grid and the number of node draws. "
                "Lower the effort preset to shorten it.")
        else:
            self.sweep_note.setText("")

    def _fill_targets(self, ds) -> None:
        """Repopulate the target lists from the run's own columns."""
        for combo, automatic in ((self.decode_target, "Automatic (genotype, or age)"),
                                 (self.regress_target, "Age (DIV)")):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(automatic, None)
            combo.blockSignals(False)
        if ds is None:
            return
        if len(ds.groups) > 1:
            self.decode_target.addItem("Genotype / group", ds.group_col)
        if len(ds.ages) > 1:
            self.decode_target.addItem("Age (DIV)", ds.age_col)
        for metric in ds.metrics:
            self.regress_target.addItem(ds.label(metric), metric)

    def set_result(self, dest: Path | None) -> None:
        self._dest = Path(dest) if dest else None
        self.open_btn.setEnabled(self._dest is not None and self._dest.exists())

    def source(self) -> Path | None:
        return self._source

    def result_folder(self) -> Path | None:
        return self._dest

    def set_running(self, running: bool) -> None:
        self.run_btn.setEnabled(not running and self._source is not None)
        self.run_btn.setText("⏳  Running…" if running else "📊  Run statistics")
        self.choose_btn.setEnabled(not running)

    def append_log(self, text: str) -> None:
        self.log.appendPlainText(text)

    def clear_log(self) -> None:
        self.log.clear()

    # ── settings ─────────────────────────────────────────────────────────────

    def settings(self):
        """A :class:`~meanap.stats.run.StatsSettings` from the current widgets."""
        from meanap.stats.run import StatsSettings

        settings = StatsSettings(
            comparisons=self.comparisons_cb.isChecked(),
            adjustment=self.adjustment_cb.isChecked() and bool(self.adjustment_sets()),
            adjust_for=self.adjustment_sets(),
            correlation=self.correlation_cb.isChecked(),
            decoding=self.decoding_cb.isChecked(),
            regression=self.regression_cb.isChecked(),
            shapley_by_age=self.shapley_cb.isChecked(),
            feature_families=self.families_cb.isChecked(),
            density_sweep=self.sweep_cb.isChecked() and self.sweep_cb.isEnabled(),
            measure_comparison=self.measures_cb.isChecked(),
            celltype_mosaic=self.mosaic_cb.isChecked(),
            celltype_subnetworks=self.subnet_cb.isChecked(),
            sweep_n_nodes=self.sweep_size.currentData(),
            decoding_target=self.decode_target.currentData(),
            regression_target=self.regress_target.currentData(),
            n_splits=self.splits.value(),
        )
        for field, value in PRESETS[self.preset.currentText()].items():
            setattr(settings, field, value)
        # The shuffles follow the preset into their box, where they can be changed.
        settings.subnetwork_metric_suite = self.suite_cb.isChecked()
        settings.subnetwork_suite_shuffles = self.suite_shuffles.value()
        settings.subnetwork_pc_nulls = (self.pc_nulls.value()
                                        if self.pc_nulls.isEnabled() else 0)
        return settings

    def choose_source_dialog(self) -> Path | None:
        """Ask for a folder or a bundle.

        Two dialogs rather than one, because Qt's file dialog cannot offer
        folders and files together: the folder chooser comes first since it is
        the common case, and cancelling it falls through to the file chooser.
        """
        folder = QFileDialog.getExistingDirectory(
            self, "Choose a run output folder (cancel to pick a .meanap bundle)")
        if folder:
            return Path(folder)
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose a .meanap bundle", "", "MEA-NAP bundle (*.meanap)")
        return Path(path) if path else None
