"""Running the whole step and writing ``5_StatsAndML/``.

The equivalent of the block at the end of ``MEApipeline.m`` that calls
``doStats``, ``featureCorrelation``, ``doLDA`` and ``doClassification`` in turn.

Everything is written twice over: once as a CSV, because the tables are the
result and someone will want them in a paper or a different plotting tool, and
once as a figure. Both go under one folder per lag, since every metric in a run
is computed per lag and mixing lags would mix several measurements of the same
recording.

Each of the four analyses is guarded. They are independent questions, and one
that fails — a mixed model that will not converge for any metric, a decoder
given a single genotype — should cost its own outputs and nothing else, the way
:mod:`meanap.pipeline.export` guards each figure family.
"""

from __future__ import annotations

import json
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from meanap.pipeline.palette import DEFAULT_SCHEME, ColorScheme
from meanap.stats.comparisons import compare_metrics
from meanap.stats.correlation import analyse_correlation
from meanap.stats.dataset import StatsDataset, load_dataset
from meanap.stats.decoding import (
    decode, decode_per_age, decoding_shapley, family_of, family_shapley,
    lda_projection,
)
from meanap.stats.density_sweep import (
    COST_INT_SUFFIX, DEFAULT_DENSITIES, attach_labels, control_effects,
    control_values, decompose_targets, retention, run_density_sweep,
    selection_sensitivity,
)
from meanap.stats.figures import StatsResults, draw_stats_figure, stats_figures
from meanap.stats.measures import compare_measures, summary_lines
from meanap.stats import celltypes
from meanap.stats.regression import regress

__all__ = ["StatsRunResult", "StatsSettings", "run_stats", "OUTPUT_DIRNAME"]

#: The folder written beside the pipeline's other numbered step folders.
OUTPUT_DIRNAME = "5_StatsAndML"


@dataclass
class StatsSettings:
    """What to run and how hard.

    The defaults are sized for a run of a few hundred recordings finishing in
    around a minute per lag. ``n_permutations`` is the one worth raising: at
    200 the smallest p-value the null can report is 1/201, which is a floor, not
    a measurement.
    """

    comparisons: bool = True
    #: Refit the 5A mixed models with covariates added — does an age or
    #: genotype effect survive holding firing rate (or anything else) fixed?
    #: (:mod:`meanap.stats.adjustment`). Cheap: one extra model per metric per
    #: set.
    adjustment: bool = True
    #: The covariate sets: preset names from
    #: :data:`meanap.stats.adjustment.PRESETS` ("rate", "activity", "size",
    #: "bursting") or columns joined by "+" ("FRmean+numActiveElec").
    adjust_for: tuple[str, ...] = ("rate", "activity")
    correlation: bool = True
    decoding: bool = True
    regression: bool = True
    #: Re-measure topology on networks thresholded to a common density, across
    #: a range. Off by default: it is a robustness analysis rather than a
    #: headline one, it needs the per-recording adjacency matrices rather than
    #: the metric tables, and it is by far the slowest thing here — the work is
    #: multiplied by both the density grid and ``sweep_subsamples``, so on 378
    #: recordings across 16 cores it was ~15 minutes without subsampling and
    #: ~25 minutes with it.
    density_sweep: bool = False
    #: Compare the measures of activity a CAT-NAP run analysed against each
    #: other (:mod:`meanap.stats.measures`). On by default and free: it reads
    #: the per-measure results the four analyses above already produced, and a
    #: run with one measure — every ephys run, and every CAT-NAP run that did
    #: not set ``Params.twop_activities`` — has nothing to compare and skips it.
    measure_comparison: bool = True
    #: Cell-level analysis of an X-linked mosaic (:mod:`meanap.stats.celltypes`):
    #: in a heterozygous culture stained for the gene, compare marker- cells
    #: with their marker+ neighbours and with cells of the reference genotypes,
    #: to tell a cell-autonomous difference from a network one. On by default;
    #: a run without cell-type calls, or without a group mixing + and - cells,
    #: skips it (writing only the label inventory when there are calls).
    celltype_mosaic: bool = True
    #: The marker whose mosaic is analysed — a ``celltype_<marker>`` column of
    #: ``CellTypeCalls.csv``.
    mosaic_marker: str = "Mecp2"
    #: Within-recording label shuffles for the marker decoder's null. Each one
    #: re-runs the cross-validation at every age, so this, not the mixed models,
    #: is what to lower for a quick look.
    mosaic_permutations: int = 100
    #: Connections within and between cell types, and each type's own
    #: sub-network, against shuffled labels (:mod:`meanap.stats.subnetworks`).
    #: On by default; a run without cell-type calls skips it. It reads the
    #: stored adjacency matrices, so a bundle is unpacked for it.
    celltype_subnetworks: bool = True
    #: Markers to analyse; empty means every marker with enough labelled
    #: network cells of both states.
    subnetwork_markers: tuple[str, ...] = ()
    #: Label shuffles per recording for the within/between statistics: matrix
    #: products, so cheap at any count.
    subnetwork_permutations: int = 1000
    #: The step-4 network metrics recomputed on each type's own network, each
    #: against same-size shuffles (:mod:`meanap.stats.subnetwork_suite`).
    #: About a second per network per shuffle: ~4 minutes for a 370-recording run on
    #: 32 cores at 20 shuffles.
    subnetwork_metric_suite: bool = True
    subnetwork_suite_shuffles: int = 20
    #: Null networks per network for the normalised participation coefficient
    #: in those metrics; 0 leaves it out. Off by default: it multiplies the
    #: cost by 2 x (shuffles + 1) x this many null networks per recording and
    #: marker, and a null network on a dense 450-cell network takes seconds.
    subnetwork_pc_nulls: int = 0

    #: Restrict to these metrics; empty means every metric the run computed.
    metrics: tuple[str, ...] = ()
    #: Continuous target for the regression. Defaults to age.
    regression_target: str | None = None
    #: Classification target. ``None`` picks genotype, or age when a run has
    #: only one genotype — the rule ``doClassification`` uses.
    decoding_target: str | None = None

    correlation_method: str = "spearman"
    redundancy_threshold: float = 0.9

    models: tuple[str, ...] = ("logistic", "lda", "linearSVM", "rbfSVM",
                               "randomForest", "kNN")
    regression_models: tuple[str, ...] = ("ridge", "elasticNet", "randomForest",
                                          "gradientBoosting")
    n_splits: int = 5
    n_repeats: int = 5
    n_permutations: int = 200
    importance_repeats: int = 10
    n_orderings: int = 200
    per_age_decoding: bool = True

    #: Attribute the *decoding* of genotype across features, within each age,
    #: and report how those shares move with age. Off for a run with one age or
    #: one group, where neither question exists.
    shapley_by_age: bool = True
    #: Redundant metrics are collapsed to this many representatives before the
    #: decomposition. The cost is roughly linear in it and in
    #: ``shapley_orderings``; the default pair takes a minute or two on a
    #: five-age run.
    shapley_max_features: int = 15
    shapley_orderings: int = 100
    #: Also decompose decoding across whole *families* of features — activity,
    #: correlation strength, network topology — with each family as one player.
    #: Cheap next to the per-feature version: three families means eight
    #: subsets per age, so the Shapley values are exact rather than sampled.
    feature_families: bool = True
    #: Classifier the decomposition scores subsets with. Shrinkage LDA because
    #: it is fast, needs no tuning, and stays defined for a one-feature subset
    #: and for a subset wider than the ~40-90 recordings one age holds.
    shapley_model: str = "lda"

    #: Densities the sweep imposes. The default is Schroeter et al. (2015)'s
    #: grid, 2% to 40% in 2% steps.
    sweep_densities: tuple[float, ...] = DEFAULT_DENSITIES
    #: Consensus-Louvain repeats per density. Step 4 uses 50; the sweep pays it
    #: once per density and the curve smooths across them, so it defaults lower.
    sweep_modularity_reps: int = 20
    #: Reduce every network to this many randomly drawn nodes before
    #: thresholding, so size is controlled as well as density. ``"auto"`` picks
    #: a low percentile of the run's own node counts (see
    #: ``sweep_node_percentile``); ``None`` leaves size uncontrolled, which on
    #: real data is the larger of the two confounds. Recordings with fewer
    #: nodes are dropped — check the retention line in the log, because they
    #: are not a random sample.
    sweep_n_nodes: int | str | None = "auto"
    #: Percentile of observed node counts ``"auto"`` targets. A higher target
    #: resolves topology better but drops more recordings, and drops them
    #: unevenly across groups. Raised from p10 to p20 on 2026-09-02: p10 landed
    #: at 23 nodes on the Yin run, and at that size a recording's
    #: cost-integrated values rank only 0.75-0.83 against well-resolved ones -
    #: fine for a group mean, too scrambled to feed decoding or regression,
    #: which pass 0.90 agreement around 40 nodes. The retention that buys is
    #: paid for in selection, but that cost is now visible rather than implicit:
    #: ``_selection_check`` reports what a tighter cohort does to every gap.
    sweep_node_percentile: float = 20.0
    #: A second, larger target. When set, the sweep is run twice and the two
    #: are decomposed into a selection and a resolution term (the A/B/C design
    #: in :mod:`meanap.stats.density_sweep`). Doubles the sweep's cost, which
    #: is why it is opt-in; the selection half alone is free and always runs.
    sweep_n_nodes_high: int | None = None
    #: Node count the free selection check restricts to, as a percentile of the
    #: run's own counts. Higher than ``sweep_node_percentile`` on purpose: the
    #: check asks what a more demanding target would have done to the cohort.
    sweep_selection_percentile: float = 40.0
    #: Also sweep with subsampling turned off, so the density control and the
    #: size control can be told apart in ``control_effects.csv`` and on
    #: ``5E7_control_effects``. Costs a second sweep; without it those outputs
    #: carry only "no control" and "density+size" and cannot attribute a change
    #: to subsampling specifically.
    sweep_density_only: bool = False
    #: Random draws averaged over per recording when subsampling.
    sweep_subsamples: int = 20

    seed: int = 0
    fig_ext: str = ".png"
    #: Trajectory figures are drawn for this many of the most strongly changing
    #: metrics; drawing all 50 makes a figure nobody reads.
    n_trajectory_metrics: int = 12


@dataclass
class StatsRunResult:
    """What the step produced, and what it could not."""

    dest: Path
    tables: list[Path] = field(default_factory=list)
    figures: list[Path] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    summary: dict = field(default_factory=dict)


def _write_table(frame: pd.DataFrame, path: Path, result: StatsRunResult) -> None:
    if frame is None or len(frame) == 0:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=False)
    result.tables.append(path)


def _note(result: StatsRunResult, figure: Path | None) -> None:
    if figure is not None:
        result.figures.append(Path(figure))


def run_stats(
    source: Path | str,
    *,
    dest: Path | str | None = None,
    settings: StatsSettings | None = None,
    scheme: ColorScheme | None = None,
    log=print,
    progress=None,
) -> StatsRunResult:
    """Run every enabled analysis over a run and write the results folder.

    *source* is an output folder or a ``.meanap`` bundle. *dest* defaults to
    ``<source>/5_StatsAndML`` for a folder, and to a sibling folder of that name
    for a bundle, since a bundle's own contents are read-only.
    """
    settings = settings or StatsSettings()
    scheme = scheme or DEFAULT_SCHEME
    source = Path(source)

    ds = load_dataset(source)
    if settings.metrics:
        ds = ds.with_metrics(list(settings.metrics))

    dest = Path(dest) if dest is not None else _default_dest(source)
    dest.mkdir(parents=True, exist_ok=True)
    result = StatsRunResult(dest=dest)

    # Four of the five analyses read the metric CSVs, which ``load_dataset``
    # has already pulled into memory. The density sweep reads the
    # per-recording adjacency matrices instead, so for a bundle it needs the
    # extraction kept alive rather than closed the moment the tables are out.
    sweep_bundle = None
    sweep_root = Path(source)
    if ((settings.density_sweep or settings.celltype_subnetworks)
            and not sweep_root.is_dir()):
        from meanap.pipeline.bundle import open_bundle

        sweep_bundle = open_bundle(source)
        sweep_root = Path(sweep_bundle.root)

    design = ds.describe()
    result.summary["design"] = design
    log(f"{design['n_recordings']} recordings from {design['n_cultures']} cultures, "
        f"{design['n_metrics']} metrics, groups {design['groups']}, "
        f"ages {design['ages']}")
    if design["n_cultures"] == design["n_recordings"]:
        log("Note: every recording maps to its own culture — either the run is "
            "cross-sectional, or the recording names do not encode the culture "
            "in a way this can read. Repeated-measures handling is inert.")

    # The mosaic analysis works on cells rather than recordings, so it reads
    # its own tables — once, here, rather than once per lag and measure.
    cells = None
    if settings.celltype_mosaic:
        try:
            cells = celltypes.load_cell_table(source, marker=settings.mosaic_marker)
        except Exception as exc:
            result.skipped.append(f"mosaic: {exc}")
            log(f"  ! could not read the cell-type tables: {exc}")

    lags = ds.lags or [None]
    # A CAT-NAP run that analysed several measures of activity is analysed once
    # per measure, exactly as it is analysed once per lag and for the same
    # reason: two measures of one recording are two measurements, and a model
    # or a decoder pooling them would treat one culture as two independent
    # samples. What compares *across* measures runs afterwards, on the results
    # collected here — see meanap.stats.measures.
    activities = ds.activities or [None]
    if len(activities) > 1:
        log(f"Measures of activity in this run: {', '.join(map(str, activities))} "
            "— each analysed separately, then compared")

    # ``{lag: {measure: results}}``, for the cross-measure comparison below.
    per_measure: dict = {lag: {"comparisons": {}, "decoding": {}} for lag in lags}

    for activity in activities:
        for lag in lags:
            sub = ds.for_lag(lag) if lag is not None else ds
            if activity is not None:
                sub = sub.for_activity(activity)
            name = _analysis_dirname(activity, lag)
            folder = dest / name
            folder.mkdir(parents=True, exist_ok=True)
            # The name, not the basename: a multi-measure run has one folder per
            # (measure, lag), and three log lines all reading "1000mslag" say
            # nothing about which measure is being analysed.
            log(f"— {name}: {len(sub.table)} recordings")

            # The analyses fill this in; the figures are drawn from it afterwards,
            # through the same catalogue the exporter and the viewer draw through
            # (meanap.stats.figures). Drawing here instead would give this module
            # its own private list of which figures exist, and three lists that
            # must agree is two too many.
            computed = StatsResults(dataset=sub, lag=lag,
                                    n_trajectory_metrics=settings.n_trajectory_metrics)
            for fn_name, fn in (
                ("comparisons", _run_comparisons),
                ("adjustment", _run_adjustment),
                ("correlation", _run_correlation),
                ("decoding", _run_decoding),
                ("regression", _run_regression),
                ("density_sweep", _run_density_sweep),
            ):
                if not getattr(settings, fn_name):
                    continue
                try:
                    fn(sub, folder, settings, result, lag, log, progress, computed,
                       sweep_root)
                except Exception as exc:  # one analysis failing must not stop the rest
                    result.skipped.append(f"{name}/{fn_name}: {exc}")
                    log(f"  ! {fn_name} failed: {exc}")
                    log(traceback.format_exc(limit=3))

            if cells is not None:
                try:
                    _run_mosaic(cells, folder, settings, result, lag, activity,
                                log, computed)
                except Exception as exc:
                    result.skipped.append(f"{name}/mosaic: {exc}")
                    log(f"  ! mosaic failed: {exc}")
                    log(traceback.format_exc(limit=3))

            if settings.celltype_subnetworks:
                try:
                    _run_subnetworks(sub, folder, settings, result, lag, activity,
                                     log, computed, sweep_root)
                except Exception as exc:
                    result.skipped.append(f"{name}/subnetworks: {exc}")
                    log(f"  ! sub-networks failed: {exc}")
                    log(traceback.format_exc(limit=3))

            _draw_all(computed, folder, settings, scheme, result, log)

            if activity is not None:
                if computed.comparisons is not None:
                    per_measure[lag]["comparisons"][activity] = computed.comparisons
                if computed.decoding is not None:
                    per_measure[lag]["decoding"][activity] = computed.decoding

    if settings.measure_comparison and len(activities) > 1:
        for lag in lags:
            try:
                _run_measure_comparison(ds, dest, settings, scheme, result, lag,
                                        per_measure[lag], log, progress)
            except Exception as exc:
                result.skipped.append(f"measures/{lag}: {exc}")
                log(f"  ! measure comparison failed: {exc}")
                log(traceback.format_exc(limit=3))

    if sweep_bundle is not None:
        sweep_bundle.close()

    _write_summary(dest, result, settings)
    log(f"Wrote {len(result.tables)} table(s) and {len(result.figures)} figure(s) "
        f"to {dest}")
    return result


def _run_density_sweep(ds: StatsDataset, folder: Path, settings,
                       result, lag, log, progress, computed,
                       source_root: Path) -> None:
    """Topology re-measured at matched density — the confound control.

    Unlike the other four this reads the per-recording adjacency matrices, not
    the metric tables, so it needs the run's ``ExperimentMatFiles``. It also
    ignores *lag* subsetting and sweeps every lag at once, because the matrices
    are stored per recording with all lags in one file and opening each file
    once per lag would be the dominant cost on a multi-lag run.
    """
    log("  density sweep: topology at matched connection density")
    # A multi-measure CAT-NAP run stores each measure's adjacency in that
    # measure's own subtree. Sweeping the run root for every measure would
    # silently re-measure the primary measure's matrices and label them with
    # whichever measure's folder they landed in.
    source_root = _activity_source_root(source_root, ds)
    n_nodes = _resolve_target_nodes(source_root, settings, log)
    sweep = run_density_sweep(
        source_root, densities=settings.sweep_densities,
        modularity_reps=settings.sweep_modularity_reps,
        n_nodes=n_nodes, n_subsamples=settings.sweep_subsamples,
        seed=settings.seed, log=log, progress=progress)
    if sweep.curves.empty:
        result.skipped.append(f"{folder.name}/density_sweep: nothing swept")
        return

    sweep.labelled = attach_labels(sweep.curves, ds)
    sweep.observed = attach_labels(sweep.observed, ds)
    sweep.group_col, sweep.age_col = ds.group_col, ds.age_col
    # This lag's rows only, so the figures match the folder they land in.
    if lag is not None and "Lag" in sweep.labelled.columns:
        sweep.labelled = sweep.labelled[sweep.labelled["Lag"] == lag]
        sweep.observed = sweep.observed[sweep.observed["Lag"] == lag]
    computed.sweep = sweep

    kept = retention(sweep.observed, ds.group_col)
    _write_table(kept, folder / "density_sweep_retention.csv", result)
    _write_table(sweep.curves, folder / "density_sweep_curves.csv", result)
    _write_table(sweep.integrated, folder / "density_sweep_integrated.csv", result)
    _write_table(sweep.observed, folder / "density_sweep_observed.csv", result)

    fragmented = sweep.labelled.groupby("Density")["lccFraction"].mean()
    intact = fragmented[fragmented >= 0.95]
    result.summary.setdefault("density_sweep", {})[str(lag)] = {
        "n_recordings": int(sweep.curves["FileName"].nunique()),
        "densities": [float(d) for d in sweep.densities],
        "observed_density_median": float(sweep.observed["ObservedDensity"].median())
        if not sweep.observed.empty else None,
        # Below this the networks fragment and path length stops being
        # comparable — the number to quote when reading the curves.
        "density_where_network_intact": float(intact.index.min())
        if len(intact) else None,
        "n_skipped": len(sweep.skipped),
        "n_nodes": sweep.n_nodes,
        "n_subsamples": sweep.n_subsamples,
        # Not a footnote: uneven retention means the size confound was traded
        # for a selection one, and the comparison needs reading accordingly.
        "retention": (kept.set_index("Group")["Fraction"].round(3).to_dict()
                      if not kept.empty else None),
    }
    log(f"    swept {sweep.curves['FileName'].nunique()} recordings; observed "
        f"density median {sweep.observed['ObservedDensity'].median():.2f}"
        + (f", network intact from {intact.index.min():.0%}" if len(intact)
           else ", fragmented at every density"))
    _controlled_families(ds, sweep, folder, settings, result, lag, log, computed)

    if sweep.n_nodes is not None and not kept.empty:
        log(f"    subsampled to {sweep.n_nodes} nodes x{sweep.n_subsamples} draws; "
            "kept " + ", ".join(f"{r.Group} {r.Fraction:.0%}"
                                for r in kept.itertuples()))
        if kept["Fraction"].max() - kept["Fraction"].min() > 0.2:
            log("    ! retention differs by more than 20 points between groups — "
                "the size confound has been traded for a selection one")

    integrated = _labelled_integrated(sweep, ds, lag)
    _selection_check(integrated, sweep, folder, settings, result, lag, log,
                     computed)
    _target_decomposition(integrated, ds, folder, settings, result, lag, log,
                          computed, source_root)
    _control_effects(sweep, ds, folder, settings, result, lag, log, computed,
                     source_root)


def _labelled_integrated(sweep, ds, lag) -> pd.DataFrame:
    """``sweep.integrated`` with group labels attached and this lag selected.

    The sweep stores the cost-integrated features unlabelled, since the object
    is written to disk and read back by the figures; the group comparisons need
    them joined, and joining once here keeps the two callers below consistent.
    """
    if sweep.integrated is None or sweep.integrated.empty:
        return pd.DataFrame()
    out = attach_labels(sweep.integrated, ds)
    if lag is not None and "Lag" in out.columns:
        out = out[out["Lag"] == lag]
    return out


def _selection_check(integrated, sweep, folder: Path, settings, result, lag,
                     log, computed) -> None:
    """What a more demanding node-count target would have done to the answers.

    Free: the sweep already run, re-aggregated over the recordings that clear a
    higher node count. That is condition C of the A/B/C design against the
    condition A the run just produced, so it isolates *selection* — the cohort
    changing — from the resolution the target would also have changed. A gap
    that moves here is partly a statement about which recordings were big
    enough to keep, and should not be quoted from one target alone.
    """
    if sweep.n_nodes is None or integrated.empty:
        return
    check = selection_sensitivity(
        integrated, sweep.observed, group_col=sweep.group_col,
        metrics=sweep.metrics, percentile=settings.sweep_selection_percentile)
    computed.sweep_selection = check
    if not check.ran:
        if check.note:
            log(f"    selection check not run: {check.note}")
        return

    _write_table(check.table, folder / "density_sweep_selection_check.csv", result)
    result.summary.setdefault("density_sweep_selection", {})[str(lag)] = {
        "node_threshold": check.threshold,
        "n_all": check.n_all,
        "n_restricted": check.n_restricted,
        "n_flagged": len(check.flagged),
        "flagged": [f"{m} ({a} vs {b})" for m, a, b in check.flagged],
        "max_abs_delta": float(check.table["Delta"].abs().max()),
    }
    log(f"    selection check: {check.n_restricted} of {check.n_all} recordings "
        f"clear {check.threshold} nodes")
    if check.flagged:
        worst = check.table.iloc[0]
        log(f"    ! {len(check.flagged)} group difference(s) move on cohort alone, "
            f"worst {worst.Metric} {worst.GapAll:+.2f} -> "
            f"{worst.GapRestricted:+.2f} ({worst.GroupA} vs {worst.GroupB}) — "
            "read these as selection, not topology")


def _target_decomposition(integrated, ds: StatsDataset, folder: Path, settings,
                          result, lag, log, computed, source_root: Path) -> None:
    """The full A/B/C decomposition, when a second target was asked for.

    Runs the sweep again at ``sweep_n_nodes_high`` and splits the difference
    between the two targets into the cohort changing (selection) and the target
    changing (resolution). The second sweep is the whole cost of this: condition
    C is a row subset of the first one.
    """
    high = settings.sweep_n_nodes_high
    if high is None or integrated.empty:
        return
    low_target = getattr(computed.sweep, "n_nodes", None)
    if low_target is None:
        log("    ! a second target needs the first one to subsample too; skipped")
        return
    if int(high) <= int(low_target):
        log(f"    ! sweep_n_nodes_high ({high}) must exceed the first target "
            f"({low_target}); skipped")
        return

    log(f"  density sweep again at {high} nodes, to separate selection from "
        "resolution")
    sweep_high = run_density_sweep(
        source_root, densities=settings.sweep_densities,
        modularity_reps=settings.sweep_modularity_reps,
        n_nodes=int(high), n_subsamples=settings.sweep_subsamples,
        seed=settings.seed, log=log)
    if sweep_high.integrated is None or sweep_high.integrated.empty:
        result.skipped.append(f"{folder.name}/target_decomposition: nothing swept")
        return

    high_integrated = _labelled_integrated(sweep_high, ds, lag)
    table = decompose_targets(integrated, high_integrated,
                              group_col=ds.group_col, metrics=sweep_high.metrics)
    if table.empty:
        result.skipped.append(
            f"{folder.name}/target_decomposition: no metric could be decomposed")
        return

    table.insert(0, "TargetLow", int(low_target))
    table.insert(1, "TargetHigh", int(high))
    computed.sweep_decomposition = table
    _write_table(table, folder / "density_sweep_target_decomposition.csv", result)

    # One row per (metric, group pair), so a metric is only worth naming when
    # every one of its pairs agrees; counting rows is the honest summary.
    led = table["Dominant"] == "selection"
    unanimous = sorted(
        metric for metric, rows in table.groupby("Metric")
        if (rows["Dominant"] == "selection").all())
    result.summary.setdefault("density_sweep_targets", {})[str(lag)] = {
        "target_low": int(low_target), "target_high": int(high),
        "n_low": int(table["NA"].iloc[0]), "n_shared": int(table["NC"].iloc[0]),
        "n_high": int(table["NB"].iloc[0]),
        "mean_abs_selection": float(table["Selection"].abs().mean()),
        "mean_abs_resolution": float(table["Resolution"].abs().mean()),
        "n_comparisons": int(len(table)),
        "n_selection_led": int(led.sum()),
        "selection_led_throughout": unanimous,
    }
    log(f"    decomposed {len(table)} group differences: mean |selection| "
        f"{table['Selection'].abs().mean():.3f} vs mean |resolution| "
        f"{table['Resolution'].abs().mean():.3f}; "
        f"{int(led.sum())}/{len(table)} led by selection")
    if unanimous:
        log("    selection-led for every group pair: " + ", ".join(unanimous)
            + " — raising the target moved these mostly by changing the cohort")


def _control_effects(sweep, ds: StatsDataset, folder: Path, settings, result,
                     lag, log, computed, source_root: Path) -> None:
    """Age and genotype effects for each metric under each level of control.

    The same statistic the 5A heatmaps report, recomputed on the controlled
    features, so "does this effect survive the control" can be read directly
    rather than inferred from two separate figures. With
    ``sweep_density_only`` set the sweep is run a second time with subsampling
    off, which is what separates the density control from the size one — the
    step between those two conditions is the subsampling effect alone.
    """
    if sweep.integrated is None or sweep.integrated.empty:
        return

    if sweep.n_nodes is None:
        # The sweep controlled density only, so that is the condition it is.
        density_only, density_and_size = sweep.integrated, None
    else:
        density_only, density_and_size = None, sweep.integrated
        if settings.sweep_density_only:
            log("  density sweep again with subsampling off, to separate the "
                "density control from the size one")
            plain = run_density_sweep(
                source_root, densities=settings.sweep_densities,
                modularity_reps=settings.sweep_modularity_reps,
                n_nodes=None, seed=settings.seed, log=log)
            if plain.integrated is not None and not plain.integrated.empty:
                density_only = plain.integrated
                _write_table(plain.integrated,
                             folder / "density_sweep_integrated_density_only.csv",
                             result)
            else:
                result.skipped.append(
                    f"{folder.name}/control_effects: the unsubsampled sweep "
                    "produced nothing")

    try:
        table = control_effects(ds, density_only=density_only,
                                density_and_size=density_and_size,
                                metrics=sweep.metrics)
    except Exception as exc:  # a model that will not fit costs only this table
        result.skipped.append(f"{folder.name}/control_effects: {exc}")
        return
    if table.empty:
        return

    computed.control_effects = table
    _write_table(table, folder / "control_effects.csv", result)

    # The metrics themselves, not just how far apart the groups are: an effect
    # size in units of each condition's own spread cannot say what either group
    # actually measured, and a control that moves every group together looks
    # identical to one that moves none of them.
    try:
        measured = control_values(ds, density_only=density_only,
                                  density_and_size=density_and_size,
                                  metrics=sweep.metrics)
    except Exception as exc:  # noqa: BLE001 - costs only this table
        result.skipped.append(f"{folder.name}/control_values: {exc}")
        measured = None
    if measured is not None and not measured.empty:
        computed.control_values = measured
        _write_table(measured, folder / "control_metric_values.csv", result)

    levels = [c for c in ("none", "density", "density+size")
              if c in set(table["Control"])]
    # How much of each effect the control removes, as the headline number.
    shrunk = None
    if "none" in levels and len(levels) > 1:
        strongest = levels[-1]
        wide = table.pivot_table(index=["Term", "Metric"], columns="Control",
                                 values="EffectSize")
        both = wide[["none", strongest]].dropna()
        if not both.empty:
            shrunk = float((both[strongest].abs() < both["none"].abs()).mean())

    result.summary.setdefault("control_effects", {})[str(lag)] = {
        "levels": levels,
        "n_rows": int(len(table)),
        "subsampling_isolated": bool(
            "density" in levels and "density+size" in levels),
        "fraction_shrunk_under_control": shrunk,
    }
    log("    effects under control: " + ", ".join(levels)
        + (f"; {shrunk:.0%} of effects shrink" if shrunk is not None else ""))
    if "density" not in levels and sweep.n_nodes is not None:
        log("    (set sweep_density_only / --sweep-density-only to separate "
            "the density control from the size one)")


def _controlled_families(ds: StatsDataset, sweep, folder: Path, settings,
                         result, lag, log, computed) -> None:
    """The family decomposition again, with topology measured under control.

    The question the sweep exists to answer is not just "do the curves
    separate" but "does topology carry anything about genotype once it is
    measured at matched density and size". That is the family decomposition
    with the topology family swapped for the cost-integrated sweep features —
    activity and correlation strength stay *raw*, because they are the
    confounders being tested against and controlling them away would defeat
    the comparison.

    Runs only when the family analysis ran too, since the point is the
    comparison against it.
    """
    if not settings.feature_families or computed.families is None:
        return
    if sweep.integrated is None or sweep.integrated.empty:
        return

    integrated = sweep.integrated.copy()
    if "Lag" in integrated.columns:
        integrated["Lag"] = integrated["Lag"].map(
            lambda k: k[len("adjM"):] if str(k).startswith("adjM") else k)
    controlled_cols = [c for c in integrated.columns
                       if c.endswith(COST_INT_SUFFIX)
                       and not c.startswith("lccFraction")]
    if not controlled_cols:
        return

    join_on = ["FileName", "Lag"] if "Lag" in ds.table.columns else ["FileName"]
    merged = ds.table.merge(integrated[join_on + controlled_cols], on=join_on,
                            how="inner")
    if len(merged) < 20:
        result.skipped.append(
            f"{folder.name}/controlled_families: only {len(merged)} recordings "
            "survive the sweep")
        return

    # Everything that is not topology, kept exactly as measured.
    others = [m for m in ds.metrics if family_of(m) in ("activity", "coupling")]
    subset = ds._with_table(merged).with_metrics(others + controlled_cols)
    fams = family_shapley(subset, target=settings.decoding_target,
                          n_splits=settings.n_splits,
                          model=settings.shapley_model, seed=settings.seed,
                          lag=lag)
    if fams.table.empty:
        return

    computed.families_controlled = fams
    _write_table(fams.table,
                 folder / "feature_family_contributions_controlled.csv", result)

    raw = computed.families.table
    raw_topo = raw[raw["Family"] == "topology"]["Unique"].mean()
    new_topo = fams.table[fams.table["Family"] == "topology"]["Unique"].mean()
    result.summary.setdefault("feature_families_controlled", {})[str(lag)] = {
        "n_recordings": int(len(merged)),
        "n_topology_features": len(controlled_cols),
        "topology_unique_raw": float(raw_topo),
        "topology_unique_controlled": float(new_topo),
        "mean_shapley": fams.table.groupby("FamilyLabel")["Shapley"].mean()
        .round(4).to_dict(),
    }
    log(f"    topology under control: unique contribution "
        f"{new_topo:+.3f} (raw topology was {raw_topo:+.3f}) "
        f"over {len(merged)} recordings")


def _resolve_target_nodes(source_root: Path, settings, log) -> int | None:
    """The common node count to subsample to, resolving ``"auto"``.

    ``"auto"`` reads the run's own node counts and takes a low percentile, so
    the target adapts to the dataset rather than being a number carried over
    from another one. Reading them means opening every adjacency file, which is
    cheap next to the sweep itself and avoids guessing.
    """
    target = settings.sweep_n_nodes
    if target is None:
        return None
    if isinstance(target, (int, np.integer)):
        return int(target) if int(target) > 0 else None
    if target != "auto":
        raise ValueError(
            f"sweep_n_nodes must be an int, None, or 'auto', not {target!r}")

    from meanap.stats.density_sweep import _adjacency_files, _clean, _matrices

    counts = []
    for _name, path in _adjacency_files(source_root):
        try:
            for raw in _matrices(Path(path)).values():
                w = _clean(raw)
                counts.append(int((w.sum(axis=1) > 0).sum()))
        except Exception:  # noqa: BLE001 - a bad file costs its own count
            continue
    if not counts:
        return None
    chosen = int(np.percentile(counts, settings.sweep_node_percentile))
    # Below this the metrics are measuring almost nothing; better to leave size
    # uncontrolled and say so than to compare 6-node graphs.
    if chosen < 15:
        log(f"    ! p{settings.sweep_node_percentile:g} of node counts is only "
            f"{chosen}; too small to subsample to, leaving size uncontrolled")
        return None
    log(f"    subsample target: {chosen} nodes "
        f"(p{settings.sweep_node_percentile:g} of {len(counts)} networks)")
    return chosen


def _draw_all(computed: StatsResults, folder: Path, settings, scheme,
              result: StatsRunResult, log) -> None:
    """Draw every figure the results support, guarded one at a time."""
    for figure in stats_figures(computed):
        path = folder / f"{figure.filename}{settings.fig_ext}"
        try:
            drawn = draw_stats_figure(computed, figure.key, path, scheme=scheme)
        except Exception as exc:  # a figure that cannot be drawn costs only itself
            result.skipped.append(f"{folder.name}/{figure.key}: {exc}")
            log(f"  ! figure {figure.key} failed: {exc}")
            continue
        _note(result, drawn)


def _default_dest(source: Path) -> Path:
    if source.is_dir():
        return source / OUTPUT_DIRNAME
    # A bundle: put the results beside it, named after it, so two bundles
    # analysed in one folder do not overwrite each other.
    return source.parent / f"{source.stem}_{OUTPUT_DIRNAME}"


def _lag_dirname(lag) -> str:
    return str(lag).replace("/", "-").replace(" ", "")


#: Folder holding the cross-measure comparison, one subfolder per lag. Its own
#: top-level folder rather than a file inside each measure's, because it belongs
#: to no single measure — filing it under one would suggest it did.
MEASURES_DIRNAME = "MeasureComparison"


def _shared_metrics(ds: StatsDataset) -> list[str]:
    """Metrics usable under *every* measure of activity, in the run's order.

    A metric that only one measure produces cannot be compared across measures:
    ``RC`` and ``effRank`` are computed on some activity types and not others,
    and the event-shape metrics (event amplitude, duration, area) exist only for
    detected peaks. They belong in that measure's own results and nowhere in a
    comparison against a measure that never had them.
    """
    per_measure = [set(ds.for_activity(a).metrics) for a in ds.activities]
    if not per_measure:
        return list(ds.metrics)
    common = set.intersection(*per_measure)
    return [m for m in ds.metrics if m in common]


def _comparable_decoding(ds: StatsDataset, shared: list[str], collected: dict,
                         settings, lag, log, progress) -> dict:
    """Decoding results for every measure, trained on the same features.

    The per-measure decoders in the folders above each use that measure's own
    usable metrics, which is right for those folders and wrong for a comparison:
    with 50 features under one measure and 47 under another, the difference in
    accuracy is partly a difference in feature set rather than in the measure.
    So unless every measure already decoded on identical features, they are
    decoded again here on the shared set.

    Reusing when the sets already agree is not just a saving — a re-run with a
    different fold split would put slightly different numbers on 5F4 than the
    ``5C`` figures beside it, for no gain.
    """
    feature_sets = {tuple(getattr(r, "features", []) or ()) for r in collected.values()}
    if collected and len(collected) == len(ds.activities) and len(feature_sets) == 1:
        return collected

    out = {}
    log(f"  decoding each measure again on the {len(shared)} metrics they share, "
        "so the scores are comparable")
    for activity in ds.activities:
        sub = ds.for_activity(activity)
        try:
            res = decode(
                sub, target=settings.decoding_target, models=settings.models,
                metrics=shared, n_splits=settings.n_splits,
                n_repeats=settings.n_repeats,
                n_permutations=settings.n_permutations,
                importance_repeats=settings.importance_repeats,
                seed=settings.seed, lag=lag, progress=progress)
        except Exception as exc:
            log(f"    {activity}: decoding failed: {exc}")
            continue
        if res.scores.empty:
            log(f"    {activity}: {_undecodable_reason(sub, shared)}")
            continue
        best = res.summary().iloc[0]
        log(f"    {activity}: best {best['Model']} at "
            f"{best['BalancedAccuracy']:.3f} balanced accuracy")
        out[activity] = res
    return out


def _undecodable_reason(ds: StatsDataset, metrics: list[str] | None = None) -> str:
    """Why this dataset produced no decoder, in terms someone can act on.

    ``decode`` returns empty for three quite different reasons and used to
    report one sentence covering all of them. The one that actually bites is the
    third: ``feature_matrix`` drops any recording with a missing value in *any*
    feature, so a single metric that is rarely computed — ``RC`` is missing for
    377 of 378 recordings on some activity types — takes the entire dataset with
    it, and the run says only "not enough data".
    """
    import numpy as np
    import pandas as pd

    names = [m for m in (metrics or ds.metrics) if m in ds.table.columns]
    frame = ds.table[names].apply(pd.to_numeric, errors="coerce")
    frame = frame.replace([np.inf, -np.inf], np.nan)
    complete = int(frame.notna().all(axis=1).sum())
    if complete >= 10:
        n_classes = ds.table[ds.group_col].nunique()
        if n_classes < 2:
            return (f"skipped: only one class of {ds.group_col} present, so there "
                    "is nothing to tell apart")
        return (f"skipped: {complete} complete recordings and "
                f"{ds.table[ds.culture_col].nunique()} cultures is too few to "
                "cross-validate")
    # Name the columns that emptied it, worst first — the actionable part.
    missing = frame.isna().sum().sort_values(ascending=False)
    culprits = [f"{name} (missing for {int(count)} of {len(frame)})"
                for name, count in missing.items() if count > 0.5 * len(frame)][:3]
    detail = ("; ".join(culprits) if culprits
              else "no single metric dominates — missing values are spread across many")
    return (f"skipped: only {complete} recordings have every metric, because "
            f"{detail}. Re-run the statistics step restricted to the metrics you "
            "need, or exclude the sparse ones.")


def _activity_source_root(root: Path, ds: StatsDataset) -> Path:
    """Where *ds*'s measure of activity stored its per-recording adjacency.

    The run root for a single-measure run and for the primary measure of a
    multi-measure one — both of which keep the top-level ``ExperimentMatFiles``
    — and the measure's own subtree otherwise. Falls back to the root when the
    subtree is absent, so a folder written before measures could be combined,
    or one whose subtree was pruned, still sweeps rather than raising.
    """
    from meanap.catnap.activities import BY_ACTIVITY_DIR, activity_slug

    activity = ds.activity
    if activity is None:
        return Path(root)
    candidate = Path(root) / BY_ACTIVITY_DIR / activity_slug(str(activity))
    return candidate if (candidate / "ExperimentMatFiles").is_dir() else Path(root)


def _analysis_dirname(activity, lag) -> str:
    """Folder for one measure at one lag, e.g. ``peaks/1000mslag``.

    A single-measure run keeps the bare lag name it has always used, so old
    results folders and new ones written the old way are laid out identically.
    """
    from meanap.catnap.activities import activity_slug

    stem = _lag_dirname(lag) if lag is not None else "all"
    return stem if activity is None else f"{activity_slug(str(activity))}/{stem}"


def _run_measure_comparison(ds: StatsDataset, dest: Path, settings, scheme,
                            result: StatsRunResult, lag, collected: dict,
                            log, progress=None) -> None:
    """Compare the measures of activity against each other, for one lag.

    Reads the per-measure comparisons and decoders the loop above already
    fitted rather than refitting anything, so the effect this reports for a
    measure is by construction the identical number that measure's own ``5A``
    table reports.
    """
    sub = ds.for_lag(lag) if lag is not None else ds
    log(f"— {MEASURES_DIRNAME}/{_lag_dirname(lag) if lag is not None else 'all'}: "
        "comparing measures of activity")
    shared = _shared_metrics(sub)
    comparison = compare_measures(
        sub, comparisons=collected.get("comparisons"),
        decoding=_comparable_decoding(sub, shared, collected.get("decoding") or {},
                                      settings, lag, log, progress),
        metrics=list(settings.metrics) or shared or None, lag=lag)
    if not comparison.ran:
        return

    folder = dest / MEASURES_DIRNAME / (
        _lag_dirname(lag) if lag is not None else "all")
    folder.mkdir(parents=True, exist_ok=True)
    _write_table(comparison.agreement, folder / "measure_agreement.csv", result)
    _write_table(comparison.differences, folder / "measure_differences.csv", result)
    _write_table(comparison.effects, folder / "measure_effects.csv", result)
    _write_table(comparison.concordance, folder / "measure_concordance.csv", result)
    _write_table(comparison.decoding, folder / "measure_decoding.csv", result)

    for line in summary_lines(comparison):
        log(line)
    result.summary.setdefault("measures", {})[str(lag)] = comparison.summary

    computed = StatsResults(dataset=sub, lag=lag, measures=comparison)
    _draw_all(computed, folder, settings, scheme, result, log)


# ── the four analyses ────────────────────────────────────────────────────────

def _run_comparisons(ds: StatsDataset, folder: Path, settings,
                     result, lag, log, progress, computed,
                     source_root: Path) -> None:
    log("  comparisons: mixed models, per-age contrasts, paired age contrasts")
    res = compare_metrics(ds)
    computed.comparisons = res
    _write_table(res.table, folder / "comparisons.csv", result)

    significant = res.significant()
    _write_table(significant, folder / "comparisons_significant.csv", result)
    result.summary.setdefault("comparisons", {})[str(lag)] = {
        "n_tests": int(len(res.table)),
        "n_significant_fdr": int(len(significant)),
    }
    log(f"    {len(significant)} of {len(res.table)} tests significant at FDR q < 0.05")


def _run_adjustment(ds: StatsDataset, folder: Path, settings,
                    result, lag, log, progress, computed,
                    source_root: Path) -> None:
    from meanap.stats.adjustment import adjusted_effects

    res = adjusted_effects(ds, settings.adjust_for, progress=progress)
    for why in res.skipped:
        log(f"  ! adjustment set skipped — {why}")
    if res.table.empty:
        return
    log("  adjustment: age and genotype effects holding "
        + "; ".join(s.label for s in res.sets) + " fixed")
    computed.adjusted = res.table
    _write_table(res.table, folder / "adjusted_effects.csv", result)
    age = res.table[(res.table["Term"] == "age") & (res.table["Adjustment"] != "none")]
    for name, rows in age.groupby("Adjustment", sort=False):
        base = res.table[(res.table["Term"] == "age") & (res.table["Adjustment"] == "none")]
        lost = set(base.loc[base["PValueFDR"] < 0.05, "Metric"]) - set(
            rows.loc[rows["PValueFDR"] < 0.05, "Metric"])
        r2 = rows["CovariateR2"].dropna()
        log(f"    {name}: {len(lost)} age effect(s) no longer significant"
            + (f"; the design explains {r2.iloc[0]:.0%} of the covariate" if len(r2) else ""))
    result.summary.setdefault("adjustment", {})[str(lag)] = {
        "sets": [s.name for s in res.sets], "skipped": res.skipped}


def _run_correlation(ds: StatsDataset, folder: Path, settings,
                     result, lag, log, progress, computed,
                     source_root: Path) -> None:
    log("  correlation: feature structure and dimensionality")
    res = analyse_correlation(
        ds, method=settings.correlation_method,
        redundancy_threshold=settings.redundancy_threshold, lag=lag)
    computed.correlation = res

    _write_table(res.overall.reset_index().rename(columns={"index": "Feature"}),
                 folder / "feature_correlation.csv", result)
    _write_table(res.redundant, folder / "redundant_features.csv", result)
    _write_table(res.variance_explained, folder / "pca_variance.csv", result)
    _write_table(res.loadings.reset_index().rename(columns={"index": "Feature"}),
                 folder / "pca_loadings.csv", result)
    result.summary.setdefault("correlation", {})[str(lag)] = {
        "n_features": int(len(res.order)),
        "effective_dimensionality": float(res.effective_dim),
        "n_redundant_pairs": int(len(res.redundant)),
    }
    log(f"    {len(res.order)} metrics, effective dimensionality "
        f"{res.effective_dim:.1f}, {len(res.redundant)} redundant pairs "
        f"(|r| >= {settings.redundancy_threshold})")


def _run_decoding(ds: StatsDataset, folder: Path, settings,
                  result, lag, log, progress, computed,
                  source_root: Path) -> None:
    log("  decoding: culture-grouped cross-validation and label-permutation null")
    res = decode(
        ds, target=settings.decoding_target, models=settings.models,
        n_splits=settings.n_splits, n_repeats=settings.n_repeats,
        n_permutations=settings.n_permutations,
        importance_repeats=settings.importance_repeats, seed=settings.seed,
        lag=lag, progress=progress)

    if res.scores.empty:
        reason = _undecodable_reason(ds)
        result.skipped.append(f"{folder.name}/decoding: {reason}")
        log(f"    {reason}")
        return

    computed.decoding = res
    _write_table(res.scores, folder / "decoding_scores.csv", result)
    _write_table(res.summary(), folder / "decoding_summary.csv", result)
    _write_table(res.predictions, folder / "decoding_predictions.csv", result)
    _write_table(res.importance, folder / "decoding_feature_importance.csv", result)
    _write_table(res.null, folder / "decoding_permutation_null.csv", result)

    best = res.summary().iloc[0]
    result.summary.setdefault("decoding", {})[str(lag)] = {
        "target": res.target, "chance": res.chance,
        "best_model": str(best["Model"]),
        "best_balanced_accuracy": float(best["BalancedAccuracy"]),
        "p_value": float(best["PValue"]) if "PValue" in best else None,
        "n_recordings": res.n_samples, "n_cultures": res.n_groups,
    }
    log(f"    best: {best['Model']} at {best['BalancedAccuracy']:.3f} balanced "
        f"accuracy (chance {res.chance:.3f})")

    proj = lda_projection(ds, target=settings.decoding_target)
    if proj:
        computed.lda = proj
        _write_table(proj["coords"], folder / "lda_projection.csv", result)
        _write_table(proj["loadings"].reset_index().rename(
            columns={"index": "Feature"}), folder / "lda_loadings.csv", result)

    if settings.per_age_decoding and len(ds.ages) > 1 and len(ds.groups) > 1:
        per_age = decode_per_age(
            ds, models=("logistic", "lda"), n_splits=settings.n_splits,
            n_repeats=settings.n_repeats, n_permutations=0,
            importance_repeats=0, seed=settings.seed)
        if per_age:
            rows = []
            for age, sub_res in per_age.items():
                frame = sub_res.summary()
                frame.insert(0, "DIV", age)
                rows.append(frame)
            computed.by_age = pd.concat(rows, ignore_index=True)
            _write_table(computed.by_age, folder / "decoding_by_age.csv", result)

    if (settings.shapley_by_age and len(ds.ages) > 1 and len(ds.groups) > 1):
        log("    attributing decoding across features, within each age")
        shapley = decoding_shapley(
            ds, target=settings.decoding_target,
            max_features=settings.shapley_max_features,
            n_orderings=settings.shapley_orderings,
            n_splits=settings.n_splits, model=settings.shapley_model,
            seed=settings.seed, lag=lag, progress=progress)
        if not shapley.table.empty:
            computed.shapley = shapley
            _write_table(shapley.table, folder / "genotype_shapley_by_age.csv",
                         result)
            _write_table(shapley.totals, folder / "genotype_shapley_totals.csv",
                         result)
            _write_table(shapley.clusters,
                         folder / "genotype_shapley_feature_clusters.csv", result)
            best = shapley.totals.loc[shapley.totals["Total"].idxmax()]
            leader = (shapley.table.groupby("FeatureLabel")["Shapley"].mean()
                      .sort_values(ascending=False))
            result.summary.setdefault("shapley_by_age", {})[str(lag)] = {
                "n_features": len(shapley.features),
                "most_decodable_age": float(best["DIV"]),
                "most_decodable_total": float(best["Total"]),
                "top_feature": str(leader.index[0]) if len(leader) else None,
                "top_feature_mean_share": float(leader.iloc[0]) if len(leader) else None,
            }
            log(f"      most decodable at DIV {best['DIV']:g} "
                f"({best['Total']:.2f} above chance); largest mean share: "
                f"{leader.index[0] if len(leader) else 'n/a'}")

    if (settings.feature_families and len(ds.ages) > 1 and len(ds.groups) > 1):
        log("    splitting that across activity / correlation / topology")
        fams = family_shapley(
            ds, target=settings.decoding_target, n_splits=settings.n_splits,
            model=settings.shapley_model, seed=settings.seed, lag=lag,
            progress=progress)
        if not fams.table.empty:
            computed.families = fams
            _write_table(fams.table,
                         folder / "feature_family_contributions.csv", result)
            _write_table(fams.totals, folder / "feature_family_totals.csv", result)
            _write_table(fams.membership,
                         folder / "feature_family_membership.csv", result)
            mean_share = (fams.table.groupby("FamilyLabel")["Shapley"].mean()
                          .sort_values(ascending=False))
            # The finding this analysis exists for: a family whose unique
            # contribution is ~0 is carrying nothing of its own.
            unique = fams.table.groupby("FamilyLabel")["Unique"].mean()
            result.summary.setdefault("feature_families", {})[str(lag)] = {
                "mean_shapley": {k: float(v) for k, v in mean_share.items()},
                "mean_unique": {k: float(v) for k, v in unique.items()},
                "n_features": fams.table.groupby("FamilyLabel")["NFeatures"]
                .first().to_dict(),
            }
            log("      mean share — " + ", ".join(
                f"{k}: {v:+.3f} (unique {unique[k]:+.3f})"
                for k, v in mean_share.items()))


def _run_regression(ds: StatsDataset, folder: Path, settings,
                    result, lag, log, progress, computed,
                    source_root: Path) -> None:
    target = settings.regression_target or ds.age_col
    log(f"  regression: predicting {target} and partitioning its variance")
    res = regress(
        ds, target=target, models=settings.regression_models,
        n_splits=settings.n_splits, n_repeats=settings.n_repeats,
        n_orderings=settings.n_orderings,
        importance_repeats=settings.importance_repeats, seed=settings.seed,
        lag=lag, progress=progress)

    if res.scores.empty:
        result.skipped.append(f"{folder.name}/regression: not enough data")
        log("    skipped: not enough data to regress")
        return

    computed.regression = res
    _write_table(res.scores, folder / "regression_scores.csv", result)
    _write_table(res.summary(), folder / "regression_summary.csv", result)
    _write_table(res.predictions, folder / "regression_predictions.csv", result)
    _write_table(res.importance, folder / "regression_feature_importance.csv", result)
    _write_table(res.decomposition, folder / "variance_decomposition.csv", result)
    _write_table(res.coefficients, folder / "regression_coefficients.csv", result)

    best = res.summary().iloc[0]
    top = res.decomposition.iloc[0] if len(res.decomposition) else None
    result.summary.setdefault("regression", {})[str(lag)] = {
        "target": res.target,
        "best_model": str(best["Model"]), "best_r2": float(best["R2"]),
        "r2_full_linear": float(res.r2_full),
        "top_feature": str(top["Feature"]) if top is not None else None,
        "top_feature_share": float(top["ShapleyShare"]) if top is not None else None,
    }
    log(f"    best: {best['Model']} at R2 = {best['R2']:.3f}; largest share of "
        f"variance: {top['FeatureLabel'] if top is not None else 'n/a'} "
        f"({top['ShapleyShare'] * 100:.0f}%)" if top is not None else "")


def _run_mosaic(cells, folder: Path, settings, result: StatsRunResult, lag,
                activity, log, computed: StatsResults) -> None:
    """Marker- against marker+ cells of a mosaic, and both against the references."""
    log(f"  cell types: {settings.mosaic_marker} mosaic")
    res = celltypes.run_mosaic(
        cells, lag=lag, activity=activity, n_splits=settings.n_splits,
        n_repeats=settings.n_repeats, n_permutations=settings.mosaic_permutations,
        seed=settings.seed, log=log)
    for attr, name in celltypes.MosaicResults.FILES.items():
        _write_table(getattr(res, attr), folder / name, result)
    for line in celltypes.summary_lines(res):
        log(line)
    if res.ran:
        pooled = res.effects[res.effects["Scope"] == "pooled"]
        result.summary.setdefault("mosaic", {})[str(lag)] = {
            "groups": {"mosaic": cells.mosaic_group, "positive": cells.pos_group,
                       "negative": cells.neg_group},
            "cell_autonomous_fdr05": int(
                ((pooled["Contrast"] == "cell-autonomous")
                 & (pooled["PValueFDR"] < 0.05)).sum()),
        }
    computed.mosaic = res


def _run_subnetworks(ds: StatsDataset, folder: Path, settings, result: StatsRunResult,
                     lag, activity, log, computed: StatsResults, run_root: Path) -> None:
    """Within- and between-type connections, and each type's own sub-network."""
    from meanap.stats import subnetworks

    res = subnetworks.run_subnetworks(
        _activity_source_root(run_root, ds), ds, lag=lag, activity=activity,
        markers=settings.subnetwork_markers,
        n_permutations=settings.subnetwork_permutations,
        seed=settings.seed, log=log, calls_root=run_root,
        metric_suite=settings.subnetwork_metric_suite,
        suite_shuffles=settings.subnetwork_suite_shuffles,
        suite_pc_nulls=settings.subnetwork_pc_nulls,
        params=_run_params(run_root))
    for line in subnetworks.summary_lines(res):
        log(line)
    if not res.ran:
        # Not applicable rather than failed (no calls, no labelled networks):
        # the log says why, as the mosaic analysis does.
        return
    for attr, name in {**subnetworks.SubnetworkResults.FILES,
                       **subnetworks.SubnetworkResults.SUITE_FILES}.items():
        _write_table(getattr(res, attr), folder / name, result)
    pooled = res.effects[(res.effects["Scope"] == "pooled")
                         & (res.effects["Contrast"] == "vs shuffle")]
    result.summary.setdefault("subnetworks", {})[str(lag)] = {
        "markers": res.markers,
        "n_recordings": {m: int(res.recordings.loc[res.recordings["Marker"] == m,
                                                    "FileName"].nunique())
                         for m in res.markers},
        "segregation_fdr05": int(((pooled["Statistic"] == "segregation")
                                  & (pooled["PValueFDR"] < 0.05)).sum()),
    }
    computed.subnetworks = res


def _run_params(run_root: Path):
    """The run's own :class:`~meanap.params.Params`, or ``None`` without one."""
    from meanap.params import PARAMS_FILENAME, load_params

    path = Path(run_root) / PARAMS_FILENAME
    return load_params(path)[0] if path.exists() else None


def _write_summary(dest: Path, result: StatsRunResult, settings: StatsSettings) -> None:
    """A machine-readable digest of the run, for the GUI and for later reading."""
    payload = {
        "settings": {k: (list(v) if isinstance(v, tuple) else v)
                     for k, v in vars(settings).items()},
        "results": result.summary,
        "tables": [str(p.relative_to(dest)) for p in result.tables],
        "figures": [str(p.relative_to(dest)) for p in result.figures],
        "skipped": result.skipped,
    }
    with open(dest / "stats_summary.json", "w") as fh:
        json.dump(payload, fh, indent=2, default=str)
