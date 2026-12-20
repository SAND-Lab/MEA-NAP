"""Functional connectivity & thresholding settings panel."""

from PyQt6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QRadioButton, QSpinBox, QVBoxLayout,
    QWidget,
)

from meanap.gui.advanced import AdvancedSection
from meanap.gui.modes import DEFAULT_MODE, MODES
from meanap.gui.tooltip import set_tooltip
from meanap.params import Params


def _lag_text(lags) -> str:
    return ", ".join(str(int(v)) for v in lags)


class ConnectivityPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)

        # ── STTC / lag ────────────────────────────────────────────────────────
        # Just the lags. Truncation was folded away here too, but it says how
        # much of each recording to read — a fact about the input, not about
        # the STTC — so it sits with the input folder on the Data tab.
        sttc_box = QGroupBox("Spike time tiling coefficient (STTC)")
        form = QFormLayout(sttc_box)

        self.lag_vals = QLineEdit(_lag_text(MODES[DEFAULT_MODE].default_lags))
        # Label, placeholder and tooltip are all set by set_timescale(), which
        # the window calls whenever the mode or the calcium imaging activity type changes.
        self._sttc_box = sttc_box
        self._lag_label = QLabel()
        form.addRow(self._lag_label, self.lag_vals)

        # ── Adjacency matrix ──────────────────────────────────────────────────
        adj_box = QGroupBox("Adjacency matrix")
        adj_layout = QHBoxLayout(adj_box)

        self._adj_group = QButtonGroup(self)
        self.weighted_btn = QRadioButton("Weighted")
        self.binary_btn = QRadioButton("Binary")
        self.weighted_btn.setChecked(True)
        self._adj_group.addButton(self.weighted_btn)
        self._adj_group.addButton(self.binary_btn)

        adj_layout.addWidget(self.weighted_btn)
        adj_layout.addWidget(self.binary_btn)
        adj_layout.addStretch()

        # ── Probabilistic thresholding ────────────────────────────────────────
        thr_box = QGroupBox("Probabilistic thresholding")
        form2 = QFormLayout(thr_box)

        self.prob_thresh_rep_num = QSpinBox()
        self.prob_thresh_rep_num.setRange(10, 10000)
        self.prob_thresh_rep_num.setValue(200)

        self.prob_thresh_tail = QDoubleSpinBox()
        self.prob_thresh_tail.setRange(0.001, 0.5)
        self.prob_thresh_tail.setDecimals(3)
        self.prob_thresh_tail.setSingleStep(0.005)
        self.prob_thresh_tail.setValue(0.05)

        # What the surrogates keep decides what an edge means, so it sits in
        # the open beside Iterations rather than under Advanced.
        self.prob_thresh_null = QComboBox()
        self.prob_thresh_null.addItem("Circular shift", "circular")
        self.prob_thresh_null.addItem("Interval jitter", "jitter")
        set_tooltip(self.prob_thresh_null,
                    "Circular shift (MATLAB's): each train is shifted whole, "
                    "so any shared activity counts — two channels that only "
                    "fire in the same network bursts, or both fire more over "
                    "the recording, come out connected.\n\n"
                    "Interval jitter: each spike is moved within its own "
                    "window (Jitter window × lag long). Every channel keeps its "
                    "rate profile, bursts included, so an edge means timing "
                    "finer than the window beyond what the two rate profiles "
                    "explain. Less tied to firing rate; gives sparser "
                    "networks.")
        self.prob_thresh_jitter_lags = QDoubleSpinBox()
        self.prob_thresh_jitter_lags.setRange(1.5, 1000.0)
        self.prob_thresh_jitter_lags.setDecimals(1)
        self.prob_thresh_jitter_lags.setSingleStep(1.0)
        self.prob_thresh_jitter_lags.setSuffix(" × lag")
        self.prob_thresh_jitter_lags.setValue(Params.prob_thresh_jitter_lags)
        set_tooltip(self.prob_thresh_jitter_lags,
                    "How far spikes may move, as a multiple of each lag: at a "
                    "10 ms lag and 5 × lag, spikes move within fixed 50 ms "
                    "windows. Coincidences finer than the window are what is "
                    "tested; co-activation slower than it is kept in the null. "
                    "Too close to 1 and the surrogates keep the very "
                    "coincidences STTC counts, so almost nothing passes.")
        self.prob_thresh_null.currentIndexChanged.connect(self._update_thr_enabled)

        self.prob_thresh_plot_checks = QCheckBox()
        self.prob_thresh_plot_checks_n = QSpinBox()
        self.prob_thresh_plot_checks_n.setRange(1, 100)
        self.prob_thresh_plot_checks_n.setValue(5)

        # Only read by a CAT-NAP correlation run; set_timescale() shows it then.
        self.corr_prob_thresh = QCheckBox()
        self.corr_prob_thresh.setChecked(True)
        set_tooltip(self.corr_prob_thresh,
                    "Keep only correlations that beat circular-shift "
                    "surrogates: each cell's binned trace is shifted by a "
                    "random offset, the correlation recomputed, and an edge "
                    "kept only if its real value is in the upper tail of its "
                    "surrogates. The test is one-sided, so negative "
                    "correlations are dropped too.\n\n"
                    "Off keeps the whole correlation matrix — every edge, "
                    "negatives included — as runs before CAT-NAP 1.9.0 did.")
        self._corr_prob_thresh_label = QLabel("Threshold correlations")
        form2.addRow(self._corr_prob_thresh_label, self.corr_prob_thresh)
        self.corr_prob_thresh.toggled.connect(self._update_thr_enabled)

        # Iterations stays in the open: it is the one here that visibly costs
        # time, so it is worth seeing before starting a run.
        form2.addRow("Iterations", self.prob_thresh_rep_num)
        form2.addRow("Surrogates", self.prob_thresh_null)
        form2.addRow("Jitter window", self.prob_thresh_jitter_lags)

        self.threshold_advanced = AdvancedSection()
        adv = self.threshold_advanced.form()
        adv.addRow("Tail percentile", self.prob_thresh_tail)
        adv.addRow("Plot random checks", self.prob_thresh_plot_checks)
        adv.addRow("Number of checks to plot", self.prob_thresh_plot_checks_n)
        form2.addRow(self.threshold_advanced)

        # ── Node and edge inclusion ───────────────────────────────────────────
        # What counts as a node, and what counts as an edge, before any metric
        # is computed. Its own box rather than a corner of "Network metrics"
        # because — unlike the two dimensionality switches below — both of
        # these are read by every pipeline and every activity type, CAT-NAP
        # included (``catnap/pipeline.py`` passes them straight through), so
        # the box must stay live in modes where that one goes quiet.
        inclusion_box = QGroupBox("Node and edge inclusion")
        form4 = QFormLayout(inclusion_box)

        self.min_activity_level = QDoubleSpinBox()
        self.min_activity_level.setRange(0.0, 1000.0)
        self.min_activity_level.setDecimals(4)
        self.min_activity_level.setSingleStep(0.005)
        self.min_activity_level.setValue(Params.min_activity_level)
        # Label text is set by set_pipeline(), which names the event the
        # running pipeline actually counts.
        self._min_activity_label = QLabel()

        self.exclude_edges_below_threshold = QCheckBox()
        self.exclude_edges_below_threshold.setChecked(True)
        set_tooltip(self.exclude_edges_below_threshold,
                    "Treat an edge that thresholding drove to zero as absent "
                    "rather than as a real edge of weight zero.\n\n"
                    "It changes the denominator of every mean taken over "
                    "edges — density, mean node degree and mean node strength "
                    "most visibly. On for MEA-NAP's whole history; switch it "
                    "off only to compare against something that counted "
                    "zero-weight edges.")

        form4.addRow(self._min_activity_label, self.min_activity_level)

        inclusion_advanced = AdvancedSection()
        inclusion_advanced.form().addRow("Exclude edges below threshold",
                                         self.exclude_edges_below_threshold)
        form4.addRow(inclusion_advanced)

        # ── Network metrics ───────────────────────────────────────────────────
        # Only the two dimensionality metrics live here, because they are the
        # only step-4 fields whose cost is worth a decision: together they are
        # roughly nine tenths of what step 4 computes, while every network
        # metric beside them is seconds. Everything else step 4 calculates is
        # cheap enough that choosing is not worth the risk of a missing column.
        metrics_box = QGroupBox("Network metrics")
        form3 = QFormLayout(metrics_box)

        self.compute_nmf = QCheckBox()
        self.compute_nmf.setChecked(True)
        set_tooltip(self.compute_nmf,
                    "NMF dimensionality metrics (num_nnmf_components, "
                    "nComponentsRelNS and the variance-explained curve).\n\n"
                    "By far the most expensive thing step 4 does — on a "
                    "64-channel 10-minute recording it is around 30s, against "
                    "3s for every network metric beside it — because it "
                    "factorises the activity matrix once per rank. Switch it "
                    "off and those columns are simply absent; nothing else "
                    "in the run changes.")

        self.compute_eff_rank = QCheckBox()
        self.compute_eff_rank.setChecked(True)
        set_tooltip(self.compute_eff_rank,
                    "Effective rank of the downsampled activity matrix "
                    "(effRank). A few seconds per recording — cheap next to "
                    "NMF, but the same kind of measure, so it can be left out "
                    "the same way.")

        self.nmf_plateau_gain = QDoubleSpinBox()
        self.nmf_plateau_gain.setRange(0.0, 1.0)
        self.nmf_plateau_gain.setDecimals(3)
        self.nmf_plateau_gain.setSingleStep(0.001)
        self.nmf_plateau_gain.setSpecialValueText("off (fit every rank)")
        self.nmf_plateau_gain.setValue(0.005)
        set_tooltip(self.nmf_plateau_gain,
                    "Where NMF's variance-explained curve stops.\n\n"
                    "The curve fits one factorisation per rank, up to the "
                    "number of active nodes, and the highest ranks cost the "
                    "most: with hundreds of sorted units they are most of "
                    "step 4. The sweep stops once variance explained passes "
                    "95%, or rises by less than this over 10 ranks. Ranks it "
                    "skips are left empty in the curve; num_nnmf_components "
                    "and nComponentsRelNS do not depend on it.\n\n"
                    "0 fits every rank, as MATLAB does. Applies to CAT-NAP's "
                    "NMF too.")

        self.compute_pca = QCheckBox()
        self.compute_pca.setChecked(True)
        set_tooltip(self.compute_pca,
                    "Principal component analysis of the binned activity: "
                    "num_pca_components (components holding more variance "
                    "than chance gives), pcaComponentsRelNS, "
                    "num_pca_components_var95, "
                    "pcaVarExplainedPC1 and pcaParticipationRatio, and the "
                    "PCA_components figure in each recording's folder, which shows the "
                    "first three components on the array beside their time "
                    "courses.\n\n"
                    "Cheap: about a tenth of a second for a 64-channel "
                    "10-minute recording, where NMF takes around 30s. Read "
                    "by CAT-NAP too.")

        self.pca_method = QComboBox()
        self.pca_method.addItem("Correlation (z-score each channel)", "correlation")
        self.pca_method.addItem("Covariance (centre only)", "covariance")
        set_tooltip(self.pca_method,
                    "What PCA decomposes.\n\n"
                    "Correlation: every channel is z-scored first, so a "
                    "component says which channels vary together whatever "
                    "their firing rates.\n\n"
                    "Covariance: channels are only centred, so the busiest "
                    "channels carry most of the variance and dominate the "
                    "first components.")

        form3.addRow("NMF dimensionality", self.compute_nmf)
        form3.addRow("PCA dimensionality", self.compute_pca)
        form3.addRow("Effective rank", self.compute_eff_rank)
        metrics_advanced = AdvancedSection()
        metrics_advanced.form().addRow("Stop NMF sweep below gain",
                                       self.nmf_plateau_gain)
        metrics_advanced.form().addRow("PCA on", self.pca_method)
        form3.addRow(metrics_advanced)

        # ── Spatial and temporal autocorrelation ─────────────────────────────
        # Its own box, live in every mode: unlike the dimensionality switches
        # above, both pipelines read these.
        st_box = QGroupBox("Spatial && temporal autocorrelation")
        form5 = QFormLayout(st_box)

        self.compute_spatiotemporal = QCheckBox()
        self.compute_spatiotemporal.setChecked(False)
        set_tooltip(self.compute_spatiotemporal,
                    "Shinn et al. (2023), Nature Neuroscience: SA_lambda and "
                    "SA_inf (how correlation falls off with distance, fitted "
                    "to the unthresholded matrix), TA_global and TA_regional "
                    "(each node's lag-1 autocorrelation).\n\n"
                    "Also SA_lambda_free, SA_amp and SA_inf_free: the same "
                    "fit without forcing coupling to 1 at zero distance, so "
                    "the length scale is not confused with coupling "
                    "strength.\n\n"
                    "SA_lambda is in electrode pitches on an MEA and in "
                    "imaging pixels on CAT-NAP. Cheap — one curve fit per "
                    "network.\n\n"
                    "Off by default: on spike and event data TA mostly "
                    "measures firing rate. Check the per-network "
                    "13_SpatialTemporalAutocorrelation figure before "
                    "reading anything into these metrics.")

        self.ta_bin_ms = QDoubleSpinBox()
        self.ta_bin_ms.setRange(1.0, 10000.0)
        self.ta_bin_ms.setDecimals(0)
        self.ta_bin_ms.setSuffix(" ms")
        self.ta_bin_ms.setValue(100.0)
        set_tooltip(self.ta_bin_ms,
                    "Spike trains and calcium events have no autocorrelation "
                    "of their own, so TA is read off their counts in bins this "
                    "wide. Continuous calcium traces (F, spks, denoised F) are "
                    "not affected: they use each lag's own correlation bin.")

        self.spatiotemporal_null_model = QCheckBox()
        self.spatiotemporal_null_model.setChecked(False)
        set_tooltip(self.spatiotemporal_null_model,
                    "The paper's spatiotemporal model: surrogate networks "
                    "built from nothing but SA and TA, with the data's density "
                    "and edge weights, scored with the same graph metrics "
                    "(ST_* columns; STrho_* for node rankings). The batch "
                    "summary — Lin's concordance per metric — goes in "
                    "4B_GroupComparisons/10_SpatiotemporalModel.\n\n"
                    "A metric the model predicts well tells recordings apart "
                    "mostly through their spatial and temporal "
                    "autocorrelation. Each repetition recomputes modularity and "
                    "betweenness, so it costs several times the network metrics.")

        self.spatiotemporal_null_reps = QSpinBox()
        self.spatiotemporal_null_reps.setRange(1, 100)
        self.spatiotemporal_null_reps.setValue(3)
        set_tooltip(self.spatiotemporal_null_reps,
                    "Model networks drawn per data network, averaged.")
        self.spatiotemporal_null_model.toggled.connect(
            self.spatiotemporal_null_reps.setEnabled)
        self.spatiotemporal_null_reps.setEnabled(False)

        form5.addRow("SA / TA metrics", self.compute_spatiotemporal)
        st_advanced = AdvancedSection()
        st_advanced.form().addRow("TA bin for events", self.ta_bin_ms)
        st_advanced.form().addRow("Spatiotemporal model", self.spatiotemporal_null_model)
        st_advanced.form().addRow("Model repetitions", self.spatiotemporal_null_reps)
        form5.addRow(st_advanced)

        self._thr_box = thr_box
        self._metrics_box = metrics_box
        layout.addWidget(sttc_box)
        layout.addWidget(adj_box)
        layout.addWidget(thr_box)
        layout.addWidget(inclusion_box)
        layout.addWidget(metrics_box)
        layout.addWidget(st_box)
        layout.addStretch()

        self.set_timescale("lag")
        self.set_pipeline("meanap")

    def set_timescale(self, kind: str) -> None:
        """Name the timescale field for the measure that will actually run.

        ``"lag"`` is the STTC coincidence window; ``"bin"`` is the length of the
        bins a CAT-NAP correlation run averages traces into before correlating
        them. Same field, same units, genuinely different quantity — so the
        label says which, rather than leaving "Lag" over a box that sets bins.
        """
        binning = kind == "bin"
        if binning:
            self._sttc_box.setTitle("Correlation binning")
            self._lag_label.setText("Bin length (ms)")
            self.lag_vals.setPlaceholderText("Comma-separated bin lengths in ms")
            set_tooltip(self.lag_vals,
                        "Traces are averaged into bins this long, then "
                        "correlated between bins — one adjacency matrix (and "
                        "one set of network metrics) per bin length. Bins are "
                        "built from whole frames, so the run log reports what "
                        "each one rounded to.")
        else:
            self._sttc_box.setTitle("Spike time tiling coefficient (STTC)")
            self._lag_label.setText("Lag values (ms)")
            self.lag_vals.setPlaceholderText("Comma-separated lag values in ms")
            set_tooltip(self.lag_vals,
                        "STTC coincidence windows, one adjacency matrix (and "
                        "one set of network metrics) per lag. The right scale "
                        "depends on how fast the signal is: ~10-25 ms for "
                        "spikes, ~1-5 s for calcium, so these follow the mode "
                        "unless you set them yourself.")

        # STTC is always thresholded; a correlation run is thresholded only if
        # the switch says so, and that switch means nothing on the STTC path.
        self._binning = binning
        self.corr_prob_thresh.setVisible(binning)
        self._corr_prob_thresh_label.setVisible(binning)
        self._update_thr_enabled()

    def _update_thr_enabled(self) -> None:
        """Grey out the surrogate settings when the run will not read them.

        Leaving them live under an unthresholded correlation run would let
        someone set an iteration count that their run never uses.
        """
        unused = self._binning and not self.corr_prob_thresh.isChecked()
        for w in (self.prob_thresh_rep_num, self.threshold_advanced):
            w.setEnabled(not unused)
        # Correlation measures always use circular shifts; the choice is the
        # STTC path's (spikes, and CAT-NAP's peaks).
        self.prob_thresh_null.setEnabled(not self._binning)
        self.prob_thresh_jitter_lags.setEnabled(
            not self._binning and self.prob_thresh_null.currentData() == "jitter")
        self._thr_box.setTitle(
            "Probabilistic thresholding  ·  off for correlation" if unused
            else "Probabilistic thresholding")

    def set_pipeline(self, mode_key: str) -> None:
        """Say whether these settings belong to the pipeline about to run.

        The tab is shared, but the dimensionality switches are read only by
        the electrophysiology step 4: CAT-NAP keeps its own NMF checkbox on
        its tab (``Params.twop_nmf``, off by default) and always computes
        effective rank. Rather than show two controls for one metric, the box
        goes quiet in CAT-NAP mode and says where the switch actually is.

        The inclusion box beside it stays live in every mode — both of its
        settings are read on the CAT-NAP path too — but the threshold is a
        rate of *something*, and the something differs: spikes off an
        electrode, calcium events out of a cell. So the field is named for
        whichever the run will count.
        """
        catnap = mode_key == "catnap"
        unit = "events/s" if catnap else "spikes/s"
        self._min_activity_label.setText(f"Min activity level ({unit})")
        set_tooltip(self.min_activity_level,
                    f"Cells whose activity rate falls below this do not count "
                    f"as active: they are left out of the active-cell count "
                    f"and the event rate statistics, their FRactive is NaN, "
                    f"and they are dropped from the adjacency matrix before "
                    f"any network metric is computed.\n\n"
                    f"Measured in {unit} over the whole recording. The default "
                    f"is 0.01. At 0 every cell counts as active, even a silent "
                    f"one, though a cell still needs at least one edge to "
                    f"stay in the network."
                    if catnap else
                    "Electrodes whose firing rate falls below this do not "
                    "count as active: they are left out of the number of "
                    "active electrodes and the firing rate statistics, their "
                    "FRactive is NaN, and they are dropped from the adjacency "
                    "matrix before any network metric is computed.\n\n"
                    "Measured in spikes/s over the whole recording. The "
                    "default is 0.01, as in the MATLAB app. At 0 every "
                    "electrode counts as active, even a silent one, though an "
                    "electrode still needs at least one edge to stay in the "
                    "network.\n\n"
                    "The same setting is also on the Spike detection tab.")
        # The NMF and effective-rank switches are ephys-only; PCA and the NMF
        # sweep setting are read by both pipelines, so they stay live.
        self.compute_nmf.setEnabled(not catnap)
        self.compute_eff_rank.setEnabled(not catnap)
        self._metrics_box.setTitle(
            "Network metrics  ·  NMF is switched on the CAT-NAP tab" if catnap
            else "Network metrics")
        set_tooltip(self._metrics_box,
                    "A CAT-NAP run takes its NMF switch from the CAT-NAP tab "
                    "and always computes effective rank, so those two "
                    "switches here are not read. PCA, and the settings under "
                    "Advanced, are." if catnap else "")

    def retune_lags_for_mode(self, from_mode: str, to_mode: str) -> tuple[int, ...] | None:
        """Move the lags onto *to_mode*'s defaults, unless they were edited.

        This tab is shared between the pipelines, but the lags that suit them
        are two orders of magnitude apart (see ``Mode.default_lags``), so
        carrying the ephys lags into CAT-NAP silently produces a run that
        finds almost no coincidences. The lags are also the field people most
        often set by hand, though, so only untouched defaults are swapped:
        anything typed survives the switch. Returns the new lags if it
        changed them, else None.
        """
        old = tuple(MODES[from_mode].default_lags)
        new = tuple(MODES[to_mode].default_lags)
        if old == new:
            return None
        try:
            current = tuple(self._parse_lags())
        except ValueError:
            return None  # mid-edit or malformed: not ours to overwrite
        if current != old:
            return None
        self.lag_vals.setText(_lag_text(new))
        return new

    def _parse_lags(self) -> list[int]:
        raw = self.lag_vals.text().strip()
        return [int(x) for x in raw.split(",") if x.strip()]

    def load(self, params: Params) -> None:
        self.lag_vals.setText(_lag_text(params.func_con_lag_val))
        if params.adj_m_type == "binary":
            self.binary_btn.setChecked(True)
        else:
            self.weighted_btn.setChecked(True)
        self.prob_thresh_rep_num.setValue(params.prob_thresh_rep_num)
        self.prob_thresh_tail.setValue(params.prob_thresh_tail)
        at = self.prob_thresh_null.findData(params.prob_thresh_null)
        self.prob_thresh_null.setCurrentIndex(at if at >= 0 else 0)
        self.prob_thresh_jitter_lags.setValue(params.prob_thresh_jitter_lags)
        self.prob_thresh_plot_checks.setChecked(params.prob_thresh_plot_checks)
        self.prob_thresh_plot_checks_n.setValue(params.prob_thresh_plot_checks_n)
        self.corr_prob_thresh.setChecked(params.twop_corr_prob_thresh)
        self.min_activity_level.setValue(params.min_activity_level)
        self.exclude_edges_below_threshold.setChecked(
            params.exclude_edges_below_threshold)
        self.compute_nmf.setChecked(params.compute_nmf)
        self.compute_eff_rank.setChecked(params.compute_eff_rank)
        self.nmf_plateau_gain.setValue(params.nmf_plateau_gain)
        self.compute_pca.setChecked(params.compute_pca)
        at = self.pca_method.findData(str(params.pca_method).lower())
        self.pca_method.setCurrentIndex(at if at >= 0 else 0)
        self.compute_spatiotemporal.setChecked(params.compute_spatiotemporal)
        self.ta_bin_ms.setValue(params.ta_bin_ms)
        self.spatiotemporal_null_model.setChecked(params.spatiotemporal_null_model)
        self.spatiotemporal_null_reps.setValue(params.spatiotemporal_null_reps)

    def save(self, params: Params) -> None:
        params.func_con_lag_val = self._parse_lags()
        params.adj_m_type = "binary" if self.binary_btn.isChecked() else "weighted"
        params.prob_thresh_rep_num = self.prob_thresh_rep_num.value()
        params.prob_thresh_tail = self.prob_thresh_tail.value()
        params.prob_thresh_null = self.prob_thresh_null.currentData() or "circular"
        params.prob_thresh_jitter_lags = self.prob_thresh_jitter_lags.value()
        params.prob_thresh_plot_checks = self.prob_thresh_plot_checks.isChecked()
        params.prob_thresh_plot_checks_n = self.prob_thresh_plot_checks_n.value()
        params.twop_corr_prob_thresh = self.corr_prob_thresh.isChecked()
        params.min_activity_level = self.min_activity_level.value()
        params.exclude_edges_below_threshold = (
            self.exclude_edges_below_threshold.isChecked())
        params.compute_nmf = self.compute_nmf.isChecked()
        params.compute_eff_rank = self.compute_eff_rank.isChecked()
        params.nmf_plateau_gain = self.nmf_plateau_gain.value()
        params.compute_pca = self.compute_pca.isChecked()
        params.pca_method = self.pca_method.currentData() or "correlation"
        params.compute_spatiotemporal = self.compute_spatiotemporal.isChecked()
        params.ta_bin_ms = self.ta_bin_ms.value()
        params.spatiotemporal_null_model = self.spatiotemporal_null_model.isChecked()
        params.spatiotemporal_null_reps = self.spatiotemporal_null_reps.value()
