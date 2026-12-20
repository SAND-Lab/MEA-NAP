"""Pipeline parameter definitions, mirroring the MATLAB Params struct."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


# ── Optional steps ───────────────────────────────────────────────────────────
#
# Steps a run does only when asked, named in :attr:`Params.optional_steps_to_run`.
# The strings match MATLAB's ``Params.optionalStepsToRun`` entries, so a
# parameter file written by either pipeline means the same thing in the other.

#: Build the recording spreadsheet from the raw data folder before step 1.
GENERATE_CSV_STEP = "generateCSV"
#: Run step 5 — statistics and machine learning — on the finished output.
STATS_STEP = "Stats"


@dataclass
class Params:
    # ── Paths ────────────────────────────────────────────────────────────────
    raw_data: str = ""
    output_data_folder: str = ""
    output_data_folder_name: str = ""
    spreadsheet_file_name: str = ""
    spreadsheet_range: str = "A2:A100000"
    spike_detected_data: str = ""
    prior_analysis_path: str = ""
    # What to do when the run would land on an existing one — two runs in a day
    # both default to ``OutputData<date>``, and the second used to overwrite the
    # first without a word. Off: write to ``…_v2`` instead and say so. On:
    # overwrite, for the caller who means it. Resuming *into* a folder is not
    # affected; that reads what it then rewrites. See pipeline/output_folders.py.
    overwrite_existing_output: bool = False
    # Pick up an interrupted run where it stopped. Writes into the *same* output
    # folder and skips any recording whose result for that step is already there
    # — so a batch cut off at recording 5 of 10 resumes at 6 rather than from
    # the start. Only artefacts that are complete count: writes are atomic, and
    # anything unreadable is redone. See pipeline/atomic.py and pipeline/resume.py.
    continue_interrupted: bool = False
    # When continuing, delete the figures of recordings the spreadsheet no
    # longer names. They are excluded from every CSV and pooled statistic
    # either way; left on disk they still show up in the output folder and the
    # report, looking like part of the analysis. Off by default because this
    # deletes results. Their data files are kept regardless — that is what
    # makes adding a recording back cheap. See pipeline/roster.py.
    prune_removed_recordings: bool = False

    # ── Recording ────────────────────────────────────────────────────────────
    fs: float = 25000.0
    d_samp_f: float = 1000.0
    potential_difference_unit: str = "uV"
    channel_layout: str = "MCS60"
    # A "Custom" layout: the file it was read from, and its rows
    # [channel, x_um, y_um] — kept here so a run and its bundle carry them.
    custom_layout_file: str = ""
    custom_layout: list = field(default_factory=list)

    # ── Spike detection ──────────────────────────────────────────────────────
    detect_spikes: bool = True
    run_spike_check_on_prev_spike_data: bool = False
    thresholds: list[float] = field(default_factory=lambda: [4.0, 5.0])
    abs_thresholds: list[float] = field(default_factory=list)
    wname_list: list[str] = field(default_factory=lambda: ["bior1.5"])
    cost_list: float = -0.12
    spikes_method: str = "bior1p5"
    filter_low_pass: float = 600.0
    filter_high_pass: float = 8000.0
    ref_period: float = 2.0
    # Refractory period for the *wavelet* detectors (bior1.5 etc.), in ms.
    # ``ref_period`` above has only ever applied to the threshold detectors,
    # in MATLAB and here: the wavelet path kept the CWT's internal 0.1 ms and
    # nothing else, so on a dense culture 5–6 % of a busy electrode's bior1.5
    # spikes were the same trough detected twice (every pair closer than
    # 0.5 ms was; measured on HP_tc043_DIV21, 2026-09-17). 0.5 ms removes
    # exactly those: pairs 0.5–1 ms apart are 95 % distinct troughs —
    # population spikes, which the full ``ref_period`` would throw away as
    # the threshold detectors do (half the spikes in a burst). Set it to
    # ``ref_period`` for parity with them, or None for the old behaviour and
    # exact MATLAB parity. See python/PIPELINE_PORT_STATUS.md.
    wavelet_ref_period_ms: float | None = 0.5
    get_template_ref_period: float = 2.0
    # Threshold (noise-sigma multiplier) for the spikes the mea wavelet's
    # template is made from (MATLAB Params.multiplier, "Wavelet multiplier").
    template_multiplier: float = 3.5
    min_peak_thr_multiplier: float = -5.0
    max_peak_thr_multiplier: float = -100.0
    pos_peak_thr_multiplier: float = 40.0
    n_spikes: int = 100
    multiple_templates: bool = False
    multi_template_method: str = "PCA"
    # Spikes/s an electrode must reach to count as active. Matches the MATLAB
    # app's default. At 0, ``rate >= 0`` holds for a silent electrode too, so
    # every electrode would count as active.
    min_activity_level: float = 0.01
    remove_inactive_nodes: bool = False
    remove_artifacts: bool = False
    # Before detecting, ask whether the voltage holds spikes at all: each
    # electrode's tails against phase-randomised surrogates of itself (its own
    # noise). Writes 1_SpikeDetection/1C_SignalQuality and warns when no
    # electrode shows spikes. See pipeline/signal_quality.py.
    signal_quality_check: bool = True
    # Seconds of each recording the check reads (from 5 s in, past start-up
    # transients). A minute is plenty to see whether spikes exist.
    signal_quality_seconds: float = 60.0

    # ── Spike sorting ────────────────────────────────────────────────────────
    # Where step 1's spike trains come from. ``detect`` is what MEA-NAP has
    # always done: one train per electrode, from the threshold/wavelet
    # detectors above. ``sort`` runs a spike sorter over the recording instead
    # and makes each *unit* a node — several per electrode where the sorter
    # separates them — so every later step works on neurons rather than
    # electrodes. Needs the ``sorting`` extra (``pip install meanap[sorting]``).
    # See python/SPIKE_SORTING_PLAN.md and pipeline/spike_sorting.py.
    # ``import`` reads units an external sorter already found (SpyKING CIRCUS,
    # Kilosort/phy, a SpikeInterface folder) from ``sorted_data_folder`` and
    # makes them the nodes exactly as ``sort`` would. See
    # python/SORTED_IMPORT_PLAN.md and pipeline/sorted_import.py.
    spike_source: str = "detect"
    # Where an ``import`` finds each recording's sorter output, matched by
    # recording name. Empty: look in ``raw_data``. The raw recording (when
    # it is in ``raw_data``) still supplies sampling rate, exact duration,
    # electrode positions and TTL events; only its metadata is read.
    sorted_data_folder: str = ""
    # "auto", "spykingcircus", "phy" or "spikeinterface". Auto tries them in
    # that order for each recording.
    sorted_data_format: str = "auto"
    # Curation labels whose units are left out of the network. ``noise`` is
    # phy's and Kilosort's word for a cluster that is not a neuron.
    sorted_drop_labels: list[str] = field(default_factory=lambda: ["noise"])
    # Which sorter, by its SpikeInterface name. ``tridesclous2`` is the
    # default: on the synthetic low-density ground truth
    # (python/benchmark_spike_sorting.py) it recovered more neurons with no
    # false-positive or over-split units, where ``mountainsort5`` — the
    # faster alternative — left several of each. ``spykingcircus2``,
    # ``lupin`` and ``kilosort4`` run but are tuned for dense probes (the
    # last needs a GPU to be worth it).
    sorter_name: str = "tridesclous2"
    # Extra keyword arguments for the sorter, layered over MEA-NAP's presets
    # for it. Anything SpikeInterface's ``run_sorter`` accepts for that sorter.
    sorter_params: dict = field(default_factory=dict)
    # The band the sorter sees. Separate from ``filter_low_pass`` /
    # ``filter_high_pass`` because those were chosen for the wavelet detector;
    # sorters cluster on waveform shape and prefer the conventional 300–6000 Hz.
    sort_freq_min: float = 300.0
    sort_freq_max: float = 6000.0
    # Subtract the median across electrodes at every sample before sorting.
    # Removes the shared noise a culture dish picks up; ``none`` to skip.
    sort_common_reference: str = "global_median"
    # Centre-to-centre electrode spacing in µm. None = the layout's known
    # pitch (200 µm MCS, 350 µm Axion); set it for a custom array.
    electrode_pitch_um: float | None = None
    # Merge units the sorter split that look like one neuron (SpikeInterface's
    # ``auto_merge_units``). Whether this helps or hurts on single-electrode
    # data is what the synthetic-ground-truth test decides — see the plan.
    sort_auto_merge: bool = False
    # Unit curation. A unit is ``good`` when it clears all three floors, ``mua``
    # (multi-unit) when its refractory violations say it is more than one
    # neuron but it is otherwise real, and ``noise`` otherwise. Which labels
    # become nodes is ``curation_keep_labels``. The violation *fraction* is
    # used deliberately: SpikeInterface's Poisson-normalised
    # ``isi_violations_ratio`` is meaningless for bursting cultures.
    curation_min_snr: float = 4.0
    # Two spikes of one unit closer than this are one spike counted twice
    # (a matcher resolving a burst); the second is dropped. 0 disables.
    sort_censor_ms: float = 0.3
    curation_refractory_ms: float = 1.5
    curation_max_rp_violation_frac: float = 0.05
    curation_min_firing_rate: float = 0.05
    curation_keep_labels: list[str] = field(default_factory=lambda: ["good", "mua"])
    # Keep the sorter's own output folder (and the preprocessed copy of the
    # recording it worked from) beside the spike file, for Phy or a second
    # look. Off because that copy is as large as the recording.
    keep_sorter_output: bool = False

    # ── Functional connectivity ──────────────────────────────────────────────
    func_con_lag_val: list[int] = field(default_factory=lambda: [10, 15, 25])
    # Analyse only ``trunc_length`` seconds of each recording: the first
    # stretch (``trunc_keep = "first"``, MATLAB's only mode) or the last
    # (``"last"``, re-zeroed so the kept window runs from 0). Applies to spike
    # times on the MEA path and to the suite2p traces on the CAT-NAP path.
    trunc_rec: bool = False
    trunc_length: float = 120.0
    trunc_keep: Literal["first", "last"] = "first"
    adj_m_type: Literal["weighted", "binary"] = "weighted"

    # ── Thresholding ─────────────────────────────────────────────────────────
    prob_thresh_rep_num: int = 200
    prob_thresh_tail: float = 0.05
    # The surrogates edges must beat: "circular" shifts each whole train (as
    # MATLAB does); "jitter" moves each spike within its own window
    # prob_thresh_jitter_lags x the lag long, keeping every train's rate
    # profile, bursts included, so only finer coincidences count as edges.
    prob_thresh_null: Literal["circular", "jitter"] = "circular"
    prob_thresh_jitter_lags: float = 5.0
    prob_thresh_plot_checks: bool = False
    prob_thresh_plot_checks_n: int = 5
    # CAT-NAP correlation measures (F / spks / denoised F): threshold the binned
    # Pearson matrix against circular-shift surrogates, with the two settings
    # above, as the STTC path always does. Off gives the raw correlation matrix
    # — every edge, negatives included — which is what runs before 1.9.0 did.
    # See catnap/adjacency.py::threshold_correlation.
    twop_corr_prob_thresh: bool = True

    # ── Burst detection ──────────────────────────────────────────────────────
    network_burst_detection_method: str = "Bakkum"
    min_spike_network_burst: int = 10
    min_channel_network_burst: int = 3
    bakkum_network_burst_isi_n_threshold: str | float = "automatic"
    # ISI_N detection segments on the gap between individual spikes, so on a
    # densely firing array one network event arrives as many short fragments
    # (see merge_close_bursts). Bursts closer together than this are one burst.
    # 0 disables merging.
    bakkum_network_burst_merge_gap_ms: float = 20.0
    single_channel_burst_detection_method: str = "Bakkum"
    single_channel_burst_min_spike: int = 5
    single_channel_isi_threshold: str | float = "automatic"

    # ── Network metrics ──────────────────────────────────────────────────────
    net_met_to_cal: list[str] = field(default_factory=lambda: [
        "aN", "Dens", "NDmean", "NDtop25", "sigEdgesMean", "NSmean",
        "ElocMean", "CC", "nMod", "Q", "PL", "Eglob", "SW", "SWw",
    ])
    # The two dimensionality metrics, and the only step-4 fields expensive
    # enough to be worth switching off: measured on the benchmark dataset (two
    # 64-channel 10-minute recordings, 3 lags) they are 63s of step 4's 70s of
    # compute, while every network metric beside them together costs 6.6s.
    #
    # MATLAB gates both on ``Params.netMetToCal`` (``ExtractNetMet.m``'s
    # ``num_nnmf_components`` / ``effRank`` branches). This port declares
    # ``net_met_to_cal`` above but has never read it, and every ``params.json``
    # ever written carries a copy of the old default — which does not list
    # either metric — so gating on that list would silently switch NMF off
    # when an old run was reproduced. Separate flags, defaulting to what the
    # pipeline has always done, cannot do that.
    #
    # Electrophysiology only: CAT-NAP has its own NMF switch (``twop_nmf``,
    # default off) and always computes effective rank.
    compute_nmf: bool = True
    compute_eff_rank: bool = True
    # Principal component analysis of the same binned activity NMF reads
    # (``pipeline/pca.py``): num_pca_components / pcaComponentsRelNS /
    # num_pca_components_var95 / pcaVarExplainedPC1 / pcaParticipationRatio,
    # and the PCA_components figure. One eigendecomposition plus 20 shuffled
    # ones, about 0.1 s for a 64-channel 10-minute recording, so it is on by
    # default. Python only. Read by both pipelines.
    compute_pca: bool = True
    # Spatial and temporal autocorrelation (Shinn et al. 2023,
    # ``pipeline/spatiotemporal.py``): SA_lambda / SA_inf / TA_global /
    # TA_regional, plus the free-start SA fit (SA_lambda_free / SA_amp /
    # SA_inf_free). Cheap — one curve fit and one lag-1 correlation per node —
    # but off by default in both pipelines: on spike and event-count data TA
    # mostly tracks firing rate, and the pinned SA_lambda is often a fit
    # artefact (see docs/python/spatiotemporal.md).
    compute_spatiotemporal: bool = False
    # Bin width for the timeseries TA-Δ₁ is read off when the activity is
    # events (spike trains, CAT-NAP ``peaks``), which have no autocorrelation of
    # their own. Continuous CAT-NAP traces use each lag's own correlation bin
    # instead, since that is the timeseries the network was built from. 100 ms
    # is what MATLAB's (unfinished) TA stub in ExtractNetMet.m chose.
    ta_bin_ms: float = 100.0
    # The paper's spatiotemporal model: surrogate networks built from SA and
    # TA alone, scored with the same graph metrics as the data (``ST_*`` /
    # ``STrho_*``). Off by default — each repetition recomputes modularity and
    # betweenness on a network the size of the data's.
    spatiotemporal_null_model: bool = False
    spatiotemporal_null_reps: int = 3
    recompute_metrics: bool = False
    min_number_of_nodes_to_cal_net_met: int = 3
    exclude_edges_below_threshold: bool = True

    # ── Node cartography ─────────────────────────────────────────────────────
    auto_set_cartography_boundaries: bool = True
    # MEApipeline.m defaults autoSetCartographyBoudariesPerLag = 1 with
    # cartographyLagVal = [10, 25, 50]; per-lag derives separate boundaries
    # from each lag's pooled PC/Z, non-per-lag uses cartography_lag_val[0].
    auto_set_cartography_boundaries_per_lag: bool = True
    cartography_lag_val: list[int] = field(default_factory=lambda: [10, 25, 50])
    hub_boundary_wm_d_deg: float = 2.5
    peri_part_coef: float = 0.625
    pro_hub_part_coef: float = 0.3
    non_hub_connector_part_coef: float = 0.8
    connector_hub_part_coef: float = 0.75

    # ── Dimensionality ───────────────────────────────────────────────────────
    eff_rank_cal_method: str = "ordinary"
    eff_rank_downsample_freq: float = 10.0
    nmf_downsample_freq: float = 10.0
    include_nmf_components: bool = False
    # NMF's per-rank sweep (the variance-explained curve) fits every rank up to
    # the number of active nodes in calNMF.m, and the highest ranks cost the
    # most. With this above 0 the sweep stops once variance explained passes
    # 95% or rises by less than this over 10 ranks; the ranks it skips are NaN
    # in nnmf_residuals / nnmf_var_explained. num_nnmf_components and
    # nComponentsRelNS do not depend on it. 0 fits every rank, as MATLAB does.
    # Read by both pipelines.
    nmf_plateau_gain: float = 0.005
    # What PCA decomposes. "correlation" z-scores every channel first, so a
    # component describes which channels vary together whatever their firing
    # rates; "covariance" only centres them, so the busiest channels dominate.
    # Binned at nmf_downsample_freq, like NMF.
    pca_method: str = "correlation"

    # ── Plotting ─────────────────────────────────────────────────────────────
    fig_ext: list[str] = field(default_factory=lambda: [".png"])
    show_one_fig: bool = True
    full_svg: bool = False
    raster_plot_upper_percentile: float = 99.0
    include_not_box_plots: bool = False
    include_channel_number_in_plots: bool = False
    use_theoretical_bounds: bool = True
    use_min_max_all_recording_bounds: bool = False
    use_min_max_per_genotype_bounds: bool = False
    min_node_size: float = 0.01
    max_node_size: float = 0.06
    node_scaling_method: str = "degree"
    node_scaling_power: float = 1.0
    kde_height: float = 0.3
    kde_width_for_one_point: float = 0.5
    raster_colormap: str = "parula"
    line_plot_shade_metric: str = "sem"
    custom_grp_order: list[str] = field(default_factory=list)
    # Colours for the group-level (2B/4B) comparison plots. Ages take a
    # sequential colormap, groups a categorical list; see
    # meanap.pipeline.palette for the presets. An explicit list of colours
    # (hex codes or names) overrides the preset, and cycles if it is shorter
    # than the number of ages or groups. Defaults reproduce MATLAB's palettes.
    age_color_scheme: str = "viridis"
    group_color_scheme: str = "meanap"
    age_colors: list[str] = field(default_factory=list)
    group_colors: list[str] = field(default_factory=list)
    network_plot_edge_threshold_method: str = "percentile"
    network_plot_edge_threshold_percentile: float = 90.0
    network_plot_edge_threshold: float = 0.1
    max_num_edges_to_plot: int = 500
    edge_subsampling_method: str = "random"
    node_layout: str = "MEA"

    # ── Pipeline control ─────────────────────────────────────────────────────
    start_analysis_step: int = 1
    stop_analysis_step: int = 4
    optional_steps_to_run: list[str] = field(default_factory=list)
    # Resume from an earlier run: read whichever steps' outputs already exist
    # from ``prior_analysis_path`` (and/or ``spike_detected_data``) instead of
    # recomputing them. Results still go to this run's own output folder — the
    # prior run is only ever read. See pipeline/resume.py.
    prior_analysis: bool = False
    # Further previous runs to read from, searched after ``prior_analysis_path``.
    # This is what combines runs: a spreadsheet naming recordings analysed in
    # different batches produces one pooled analysis over all of them, with
    # nothing recomputed. See pipeline/resume.py.
    prior_analysis_paths: list[str] = field(default_factory=list)
    # Seed for every stochastic stage (step-3 thresholding, modularity, null
    # models, NMF, example-trace picking). None = fresh OS entropy each run,
    # matching MATLAB, which seeds nothing. See pipeline/rng.py.
    random_seed: int | None = None
    # How much the run log says: "Normal", "Verbose" or "Debug", additive in
    # that order. See pipeline/verbosity.py, which also accepts MATLAB's names
    # ('High', 'Silent') so a params file from that pipeline keeps its intent.
    verbose_level: str = "Normal"
    time_processes: bool = False
    output_spreadsheet_file_type: str = "csv"
    # Express mode: skip every figure that can be rebuilt from the run's data,
    # and write a single shareable ``.meanap`` bundle instead. Only the
    # quality-control figures that depend on raw data too large to carry (calcium imaging
    # traces; step-1 spike-detection checks) are still saved as images. A viewer
    # reconstructs the rest on demand — see pipeline/bundle.py.
    express_mode: bool = False

    # ── Remote data ──────────────────────────────────────────────────────────
    # ``raw_data`` may be a Dropbox folder share link instead of a path. Then
    # recordings are fetched one at a time and dropped once analysed, so a batch
    # can exceed local disk — see meanap/remote/. Nothing else needs setting:
    # the cache and derived folders default under ``output_data_folder``.
    #
    # Where fetched recordings are held. Empty = <output_data_folder>/MEANAP-cache.
    cache_dir: str = ""
    # Ceiling on that cache, in GB. None = a quarter of free disk, capped at 50.
    cache_budget_gb: float | None = None
    # How many recordings to fetch ahead of the one being analysed. 1 hides the
    # download behind the compute for most datasets; each extra level costs
    # another recording's worth of local storage for diminishing return.
    prefetch_depth: int = 1

    # ── Parallelism ──────────────────────────────────────────────────────────
    # None = auto-size against available cores/RAM (see pipeline/parallel.py).
    # Step 1 threads over channels on one shared ~3.8 GB array (RAM-safe);
    # steps 3/4 run recordings in separate processes (CPU-bound, low RAM).
    spike_detection_channel_workers: int | None = None
    recording_workers: int | None = None

    # ── Calcium imaging / CAT-NAP ────────────────────────────────────────────
    # Master switch (MATLAB ``Params.suite2pMode``): when True the pipeline
    # analyses suite2p calcium-imaging output instead of raw MEA recordings.
    # The CAT-NAP execution path (steps 2-4) is being ported — see
    # python/CATNAP_PORT_PLAN.md.
    suite2p_mode: bool = False
    # Where CAT-NAP writes the files it derives from suite2p output (denoising
    # results, the cached ``ops`` fields). Empty means: beside the suite2p
    # inputs for local data — what every run did before this existed — and
    # <output_data_folder>/MEANAP-derived when the source is remote, where
    # writing back is impossible. See catnap/derived.py.
    derived_data_folder: str = ""
    twop_activity: str = "peaks"
    # Extra measures of activity to analyse alongside ``twop_activity`` in the
    # same run. Empty (the default, and what every settings file written before
    # this existed carries) means the run analyses ``twop_activity`` alone and
    # is named exactly as it always was. Listing more makes the measure an axis
    # of the output — an ``ActivityType`` column in every CAT-NAP table, an
    # activity-prefixed folder per figure set, and the cross-measure comparison
    # in step 5 (:mod:`meanap.stats.measures`), which is the point: the choice
    # of measure changes both the numbers and, sometimes, the conclusion, and
    # that was previously invisible. See :mod:`meanap.catnap.activities`.
    twop_activities: tuple[str, ...] = ()
    twop_redo_denoising: bool = False
    remove_nodes_with_no_peaks: bool = False
    num_2p_traces: int = 3
    twop_denoising_threshold: float = 1.3
    twop_denoising_time_before_peak: float = 1.0
    twop_denoising_time_after_peak: float = 2.05
    # Refractory period between detected calcium events (``find_peaks`` distance),
    # in **seconds** — the knob that stops one transient being counted as
    # several. ``None`` keeps the original script's hard-coded 50 *frames*,
    # which is what the MATLAB reference run used and what the parity test
    # checks; because it is a frame count it means a different interval at every
    # acquisition rate (3.3 s at 15 Hz, 1.5 s at 33 Hz). Set it in seconds to
    # make the refractory period mean the same thing across a mixed-rate batch.
    twop_min_event_interval: float | None = None

    # Cross-day cell tracking (see catnap/tracking/, designed in
    # python/CATNAP_CELLTRACKING_PLAN.md). Off by default: it needs multi-DIV
    # chains of the same field of view, which not every dataset has.
    track_cells: bool = False
    # Chains whose measured field-of-view offset is below this are tracked
    # *unregistered*. Two density bins: correcting a smaller offset than we can
    # measure injects more error than it removes, and did so for 47 day-pairs.
    track_min_shift_px: float = 16.0
    # A day-pair below this ROI-layout agreement is a different field of view;
    # its measured displacement is noise and must not constrain the offset solve.
    track_reliable_ncc: float = 0.45
    # A match rate below this is indistinguishable from the false-positive
    # floor. **Derive this from controls for your own rig** — 0.10 is the
    # measured floor for the Mecp2 dataset (foreign-FOV max 0.091) and does not
    # transfer. The pre-existing 0.05 convention sits *below* that floor.
    track_tracked_threshold: float = 0.10
    # After ROICaT, a tracked cell missing on a day is completed with the one
    # unmatched cell sitting within this radius of where it should be. By
    # activity those cells are indistinguishable from ROICaT's own matches
    # (fingerprint AUC 0.675 vs 0.684); ROICaT declines them on footprint shape.
    # 0 turns completion off. The added members are flagged everywhere.
    track_completion_radius_px: float = 10.0
    # suite2p's neuropil coefficient, for the validation traces.
    track_neuropil_coeff: float = 0.7
    # Validate matches against activity the matcher never saw. Costs one pass
    # over the traces and is what makes a match rate interpretable.
    track_validate_activity: bool = True
    # Cells per chain in the QC page; 0 means every tracked cell. A cap samples
    # across the ranking, worst first, rather than taking the top. Each cell
    # costs ~34 kB (crops + traces), so a cap only matters for bundle size --
    # a 265-cell chain is ~9 MB uncapped.
    track_viewer_cells: int = 0
    python_path: str = ""

    # Cell-type subnetwork analysis (see catnap/subnetwork.py). When enabled,
    # each recording's putative-cell-type spreadsheet splits the network into
    # named groups; the pipeline then re-runs the step-4 metrics on each
    # group's induced subgraph, splits the whole-network node metrics by group,
    # and summarises within- vs between-type edge mixing.
    # Emit the field-of-view figure: suite2p's mean projection beside the
    # network, on shared axes, so nodes can be checked against the imaged
    # cells. Not drawn *under* the network plots — a few hundred nodes and a
    # dense edge set cover the image completely.
    twop_network_background: bool = True
    # Size network-plot nodes from how densely the cells are packed. Node sizes
    # are in data units and the default was tuned for ~60 MEA electrodes, which
    # draws each node several times the inter-cell distance on a calcium imaging field.
    twop_auto_node_size: bool = True
    # NMF dimensionality metrics on the calcium imaging activity matrix. MATLAB computes
    # these in ``ExtractNetMet.m`` for suite2p runs too, but they are markedly
    # more expensive than the effective rank beside them and the factorisation
    # is far less established on calcium events than on spike trains — so on
    # this path they are opt-in rather than, as in electrophysiology,
    # unconditional. ``effRank`` is always computed.
    twop_nmf: bool = False
    twop_subnetwork_analysis: bool = False
    # Redraw the whole step-4A figure set once per cell-type subnetwork, beside
    # the whole-network version. Multiplies the per-recording figure count by
    # roughly the number of groups, so it is separable from the analysis itself.
    twop_subnetwork_network_plots: bool = True
    # Explicit path to the cell-type spreadsheet; "" auto-discovers one inside
    # each recording's folder (same rule as MEApipeline.m, extended to xlsx).
    twop_cell_type_file: str = ""
    # None      → one subnetwork per spreadsheet column;
    # "E/I"     → excitatory vs inhibitory, derived from the markers present;
    # dict      → {group name: boolean marker expression}, e.g.
    #             {"Inhibitory": "GAD+ | PV+ | SST+"}.
    twop_subnetwork_groups: dict[str, str] | str | None = None
    # Optional definitions for the developmental and cross-sectional cell-ID
    # comparisons. Unlike ``twop_subnetwork_groups``, these do not create
    # induced subnetworks, and their expressions are evaluated against the
    # final three-state calls (``Mecp2+`` / ``Mecp2-`` / unknown). For example:
    # {"Mecp2+ PV+": "Mecp2+ & PV+", "Mecp2- PV+": "Mecp2- & PV+"}.
    # None preserves the historical behaviour of reusing subnetwork groups.
    twop_celltype_comparison_groups: dict[str, str] | None = None

    # ── Stimulation (MEA-Stim) ───────────────────────────────────────────────
    # See src/meanap/stim/ and python/MEASTIM_PORT_PLAN.md. When
    # ``stimulation_mode`` is set, the pipeline runs the stim analysis right
    # after spike detection (step 1), mirroring MATLAB's MEApipeline where
    # stim detection/cleaning run at the end of step 1 and the stim analysis at
    # the end of step 2 — not after step 4.
    stimulation_mode: bool = False
    automatic_stim_detection: bool = False
    stim_detection_method: str = "longblank"   # absPosThreshold|absNegThreshold|stdNeg|blanking|longblank|axionStimEvents (from the Axion .raw)|maxwellTTL|eventsCSV
    stim_detection_val: float = 150.0
    stim_refractory_period: float = 2.9        # s
    stim_duration: float = 0.00012             # s
    stim_duration_for_plotting: float = 0.1    # s
    min_blanking_duration: float = 0.004       # s (longblank/blanking run length)
    stim_time_diff_threshold: float = 0.005    # s (pattern-match tolerance)
    stim_analysis_window: list[float] = field(default_factory=lambda: [-0.03, 0.03])  # s
    post_stim_window_dur: float = 0.5          # ms (post-stim ignore window)
    stim_raw_data_processing: str = "none"     # none|medianAbs
    stim_raster_bin_width: float = 0.1         # s
    stim_n_shuffles: int = 500
    stim_shuffle_alpha: float = 0.05
    # Event-driven stimulation (light, sound…): stim_detection_method
    # "maxwellTTL" reads the raw MaxWell file's TTL log, "eventsCSV" reads
    # <recording>_events.csv (time_s[,condition]) from stim_events_folder
    # (else the raw data folder). No node is stimulating and nothing is
    # blanked. See stim/events.py and python/SORTED_IMPORT_PLAN.md.
    stim_events_folder: str = ""
    stim_event_ttl_rule: str = "auto"          # auto | rise:<bit> | fall:<bit> | value:<v>
    stim_event_min_interval: float = 0.05      # s — closer markers merge
    # How TTL events become conditions (the "patterns" of an event run):
    # "single" — all one; "alternate" — cycle through the labels below in
    # event order (e.g. ON, OFF for a flash marked at each transition).
    stim_event_condition_mode: str = "single"
    stim_event_condition_labels: list[str] = field(default_factory=list)
    # Stimulus-triggered networks (stim/evoked_network.py), per condition and
    # per lag in func_con_lag_val: STTC over the windows after each event
    # (evoked) and the equally long windows before it (baseline), plus noise
    # correlations of trial-by-trial counts. "trial_shuffle" keeps an edge
    # only if it beats each node's own stimulus-locked response reordered
    # across trials — co-variation beyond shared drive; "circular" is step
    # 3's circular-shift test (total co-activity, stimulus drive included).
    # Step 1 drops detections that fall in a stimulation blank (the same
    # windows the stim step removes), so the amplifier's blank-release step
    # is not counted as a spike in the step-1 checks or steps 2-4.
    # Electrical stimulation only, and only with stimulation_mode on.
    stim_drop_artifact_spikes: bool = True
    stim_network: bool = True
    stim_network_window: list[float] = field(default_factory=lambda: [0.0, 0.5])  # s
    stim_network_null: str = "trial_shuffle"
    stim_network_rep_num: int = 200
    stim_network_alpha: float = 0.05
    # How each epoch's STTC is computed. "trial_mean": within each trial's
    # window, averaged over the trials in which both nodes fired (a pair needs
    # 5 such trials, else it is undefined and never an edge) — slow shared
    # activity states, busier on some trials than others, then no longer pass
    # for edges. "pooled": over all the windows laid end to end (before 1.18.4).
    # trial_mean needs the trial_shuffle null; with "circular" pooled is used.
    stim_network_sttc: str = "trial_mean"
    # A third epoch after the evoked one, for whether the network outlasts the
    # stimulus. Empty: as long as the evoked window and straight after it
    # (evoked 0.002-0.05 s gives post 0.05-0.098 s), so all three epochs are
    # equally long — STTC depends on window length. [start, end] s after the
    # event sets it instead. Events whose post window would reach the next
    # stimulus's baseline are left out of every network, as for the others.
    stim_network_post_window: list[float] = field(default_factory=list)
    # Alongside the networks (stim/consistency.py): does the response drift
    # over trials (per-node trend, and whether the response pattern of trials
    # far apart is less alike than of trials close together); and do networks
    # built from half the trials agree — odd vs even (reliability), first vs
    # second half (change over the recording). Electrical stimulation and
    # event-driven runs alike.
    stim_trial_consistency: bool = True
    stim_split_half: bool = True
    # Step 4's node metrics (strength, controllability, participation, …) of
    # every baseline / evoked / post-stimulus network, for each edge
    # weighting (stim/node_metrics.py): StimNetwork_NodeMetrics.csv and
    # figure 17.
    stim_node_metrics: bool = True
    # Group pulses, not electrodes, into conditions (stim/sequences.py): pulses
    # on any electrodes that follow each other within stim_sequence_gap (ms)
    # are one stimulus, identified by which electrodes were pulsed in what
    # order. Needed for temporal patterns (a left-to-right sweep vs
    # right-to-left), which electrode grouping mixes up. Applies to every
    # stim output; MATLAB has no counterpart. Off: MATLAB's pattern grouping.
    stim_group_sequences: bool = False
    stim_sequence_gap: float = 50.0            # ms
    # Group-level half-violins of the stimulus networks, by condition (stim/group_plots.py).
    stim_group_plots: bool = True

    def to_stim_params_dict(self) -> dict:
        """Map the stim fields to the camelCase dict the ``meanap.stim`` ports use.

        ``fs`` is added by the caller from each recording's own sampling rate.
        """
        return {
            "stimDetectionMethod": self.stim_detection_method,
            "stimDetectionVal": self.stim_detection_val,
            "stimRefractoryPeriod": self.stim_refractory_period,
            "stimDuration": self.stim_duration,
            "stimDurationForPlotting": self.stim_duration_for_plotting,
            "minBlankingDuration": self.min_blanking_duration,
            "stimTimeDiffThreshold": self.stim_time_diff_threshold,
            "stimAnalysisWindow": list(self.stim_analysis_window),
            "postStimWindowDur": self.post_stim_window_dur,
            "stimRawDataProcessing": self.stim_raw_data_processing,
            "rasterBinWidth": self.stim_raster_bin_width,
            # The method the spike file holds: "sorted" for a sorted or
            # imported run, whose trains are stored under no detector's name.
            "SpikesMethod": active_spike_method(self),
            "Nshuffles": self.stim_n_shuffles,
            "shuffleAlpha": self.stim_shuffle_alpha,
            "fs": self.fs,
        }


#: Name of the parameter snapshot written into every output folder.
#: The method name sorted spike trains are stored under in ``_spikes.npz``,
#: beside the detectors' ``thr4`` / ``bior1p5``.
SORTED_METHOD = "sorted"


def active_spike_method(params: "Params") -> str:
    """The method steps 2–4 read from the spike file.

    ``spikes_method`` names a detector; when the run sorts spikes instead there
    (or imports sorted units) there is exactly one train per node, stored as
    :data:`SORTED_METHOD`, so that is
    what every later step must read whatever ``spikes_method`` says — the
    field keeps its value so switching back to detection restores it.
    """
    return SORTED_METHOD if params.spike_source in ("sort", "import") else params.spikes_method


PARAMS_FILENAME = "params.json"

#: Path fields that may hold a remote URL rather than a local path. A share
#: link is an unauthenticated grant of access to the whole dataset, and
#: ``params.json`` is packed into every ``.meanap`` bundle — so without this,
#: sending someone your results would also send them your data. Redaction is by
#: *value*: a local path in the same field is left alone, since it reveals a
#: directory layout rather than a way in.
SECRET_URL_FIELDS = ("raw_data", "prior_analysis_path", "spreadsheet_file_name")

REDACTED = "<remote source redacted>"


def is_remote_url(value: str) -> bool:
    """Whether a path field is actually a URL."""
    return isinstance(value, str) and "://" in value


def redact(raw: dict) -> dict:
    """Replace remote URLs with a placeholder, for params leaving the machine.

    A placeholder rather than an empty string: a reader should be able to tell
    that something was removed, not conclude the field was never set.
    """
    out = dict(raw)
    for key in SECRET_URL_FIELDS:
        if is_remote_url(out.get(key, "")):
            out[key] = REDACTED
    return out


def default_cache_dir(params: "Params") -> Path:
    """Where fetched recordings are held, if not configured.

    Under ``output_data_folder`` — the *parent* of the dated run folders — so
    successive runs share one cache instead of re-fetching everything.
    """
    if params.cache_dir:
        return Path(params.cache_dir)
    base = Path(params.output_data_folder or ".")
    return base / "MEANAP-cache"


def default_derived_dir(params: "Params", remote: bool) -> str:
    """Where CAT-NAP writes files it derives from suite2p output.

    Beside the inputs for local data (unchanged behaviour); under
    ``output_data_folder`` when remote, where writing back is impossible.
    Shared across runs, so denoising is not repeated every time.
    """
    if params.derived_data_folder:
        return params.derived_data_folder
    if not remote:
        return ""
    return str(Path(params.output_data_folder or ".") / "MEANAP-derived")


def mode_for_params(params: "Params") -> str:
    """Which pipeline these settings describe: ``meanap`` / ``catnap`` / ``meastim``.

    Mirrors ``meanap.gui.modes.mode_for_params``, duplicated here so the
    non-GUI path can stamp output without importing Qt.
    """
    if getattr(params, "suite2p_mode", False):
        return "catnap"
    if getattr(params, "stimulation_mode", False):
        return "meastim"
    return "meanap"


def save_params(params: Params, output_root: Path | str) -> Path:
    """Write ``params.json`` into an output folder.

    Two reasons this exists. Reproducibility: until now an output folder
    recorded nothing about the settings that produced it, so a run could not be
    repeated from its own results. And reconstruction: nearly every plotting
    routine reads ``Params`` (channel layout, colour maps, node sizing, group
    order, edge-threshold rules), so a bundle that omits it cannot redraw
    anything faithfully.
    """
    import dataclasses
    import json

    from meanap.version import version_stamp

    path = Path(output_root) / PARAMS_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dataclasses.asdict(params)
    # Stamped under a reserved key rather than as a Params field: it describes
    # the code, not a setting, and ``load_params`` must not try to restore it
    # onto a dataclass that has no such attribute.
    payload["_meanap"] = version_stamp(mode_for_params(params))
    with open(path, "w") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
    return path


def load_params(path: Path | str) -> tuple[Params, list[str]]:
    """Read a ``params.json`` back, tolerating version skew.

    Returns ``(params, unknown_keys)``. Fields the file doesn't carry keep their
    defaults; fields this version doesn't know are dropped and reported rather
    than raising, because bundles get shared between people running different
    versions of the port and a single renamed field should not make a whole run
    unopenable.
    """
    import dataclasses
    import json

    with open(path) as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict):
        raise ValueError(f"{path} does not contain a parameter object")

    known = {f.name for f in dataclasses.fields(Params)}
    # Keys beginning with "_" are reserved metadata written beside the settings
    # (the version stamp), not settings that failed to load — reporting them as
    # unknown would tell users their file was written by a newer version every
    # single time.
    unknown = sorted(k for k in set(raw) - known - RETIRED_PARAMS if not k.startswith("_"))
    return Params(**{k: v for k, v in raw.items() if k in known}), unknown


#: Settings this version no longer has, which a saved file may still carry.
#: They load as if absent and are not reported as unknown (they are not from a
#: newer version). ``axion_stim_csv``: the axionStimEvents method reads the
#: stimulated electrodes from the Axion ``.raw`` itself now.
RETIRED_PARAMS = frozenset({"axion_stim_csv"})


def params_version_stamp(path: Path | str) -> dict:
    """The version stamp inside a ``params.json``, or ``{}`` if it has none.

    Runs made before stamping existed simply have no stamp; that is a fact
    about the run, not an error, so callers get an empty dict and can say
    "unknown" in their own words.
    """
    import json

    try:
        with open(path) as fh:
            raw = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}
    stamp = raw.get("_meanap") if isinstance(raw, dict) else None
    return stamp if isinstance(stamp, dict) else {}
