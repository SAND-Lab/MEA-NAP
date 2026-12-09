"""The catalogue of step-5 figures, and how to draw one from stored results.

Three places need to draw these figures: the step itself
(:mod:`meanap.stats.run`), the bundle exporter, and the viewer. Left to
themselves each would carry its own list of which figures exist and how each is
made, and the three lists would drift — the failure mode being a figure the
viewer silently never offers because nobody updated its copy. So the list lives
here once, as :func:`stats_figures`, and everything draws through
:func:`draw_stats_figure`.

**Figures are redrawn from the tables, not from the analyses.** Re-running the
decoders to look at a confusion matrix would take minutes; the CSVs the step
already writes hold everything the figures need, so :func:`load_results` reads
them back and the drawing is fast enough to do on demand. Two of the analyses
are recomputed rather than read — the correlation structure and the discriminant
projection — because both are deterministic, take well under a second, and
would otherwise need their own on-disk formats (a per-group-and-age stack of
matrices, and a set of eigenvalues) for no gain.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from meanap.stats.comparisons import ComparisonResults
from meanap.stats.dataset import StatsDataset
from meanap.stats.decoding import DecodingResults
from meanap.stats.regression import RegressionResults

__all__ = [
    "FIGURE_GROUPS",
    "StatsFigure",
    "StatsResults",
    "draw_stats_figure",
    "load_results",
    "stats_figures",
]

#: Presentation order and display names for the four analyses. Also the prefix
#: each family's filenames carry (``5A_``…``5D_``), which is what makes an
#: output folder sort into reading order.
FIGURE_GROUPS: tuple[tuple[str, str, str], ...] = (
    ("comparisons", "Group and age comparisons", "5A"),
    ("correlation", "Feature structure", "5B"),
    ("decoding", "Decoding", "5C"),
    ("regression", "Variance attribution", "5D"),
    ("density", "Topology at matched density", "5E"),
    ("measures", "Measure of activity", "5F"),
    ("celltype", "Cell type: mosaic", "5G"),
    ("subnetwork", "Cell type: sub-networks", "5H"),
)


@dataclass(frozen=True)
class StatsFigure:
    """One drawable figure: how to name it, address it, and where it lands."""

    #: Stable address, unique within a lag. Used by the viewer as a request key.
    key: str
    label: str
    #: One of :data:`FIGURE_GROUPS`' keys.
    group: str
    #: Filename stem the pipeline writes, without extension.
    filename: str
    #: One sentence saying what the figure shows — the viewer's caption, and
    #: the HTML report's.
    caption: str = ""


@dataclass
class StatsResults:
    """Everything one lag's analyses produced, however it was obtained.

    Either computed fresh by :mod:`meanap.stats.run` or read back from a
    results folder by :func:`load_results`; the figures cannot tell the
    difference, which is the point.
    """

    dataset: StatsDataset
    lag: object = None
    comparisons: ComparisonResults | None = None
    #: The 5A effects refitted with covariates (:mod:`meanap.stats.adjustment`).
    adjusted: pd.DataFrame | None = None
    #: Whether 5A4 may be fitted on demand from :attr:`dataset` when the run
    #: wrote no ``adjusted_effects.csv`` (a run from before the analysis
    #: existed). The viewer sets it; the fits take about a second.
    adjust_live: bool = False
    #: How 5A4 is drawn: ``term``, ``show`` and ``sort`` for
    #: :func:`meanap.stats.plots.plot_adjusted_effects` (the viewer's picker).
    adjust_view: dict = field(default_factory=dict)
    correlation: object = None
    decoding: DecodingResults | None = None
    lda: dict | None = None
    by_age: pd.DataFrame | None = None
    #: Per-age Shapley attribution of decoding performance.
    shapley: object = None
    #: The same, with whole feature families as the players.
    families: object = None
    #: Topology swept across imposed densities, with group/age labels attached.
    sweep: object = None
    #: The family decomposition with topology measured under density and size
    #: control, for comparison against :attr:`families`.
    families_controlled: object = None
    #: How far the group differences move when the sweep is re-read over only
    #: the larger networks — the selection half of the A/B/C design, which
    #: costs nothing beyond the sweep already run.
    sweep_selection: object = None
    #: The full A/B/C decomposition, when a second subsample target was run.
    sweep_decomposition: object = None
    #: Age and genotype effects per metric under each level of control — the
    #: 5A statistic recomputed on the controlled features.
    control_effects: object = None
    #: The metrics themselves, per group and age, under each level of control.
    control_values: object = None
    regression: RegressionResults | None = None
    #: Cross-measure comparison for a CAT-NAP run that analysed several
    #: measures of activity (:class:`meanap.stats.measures.MeasureComparison`).
    #: Unlike every other field here this describes the *lag* rather than one
    #: measure of it, so it is filled on a results object of its own rather
    #: than on any single measure's.
    measures: object = None
    #: The cell-level analysis of an X-linked mosaic
    #: (:class:`meanap.stats.celltypes.MosaicResults`): marker- and marker+
    #: cells of the heterozygous cultures against each other and against the
    #: reference genotypes.
    mosaic: object = None
    #: Connections within and between cell types, and each type's own
    #: sub-network, against label shuffles
    #: (:class:`meanap.stats.subnetworks.SubnetworkResults`).
    subnetworks: object = None
    #: How many metrics the trajectory figure draws. Carried on the results
    #: rather than passed to every call, because the figure catalogue has to
    #: know whether that figure exists at all before anyone asks to draw it.
    n_trajectory_metrics: int = 12
    #: Where these came from, for a caption that has to be honest about it.
    source: str = "computed"


# ── the catalogue ────────────────────────────────────────────────────────────
#
# The prose lives here once and is read three ways: by ``stats_figures`` for the
# viewer's labels and captions, by ``report_patterns`` for the HTML report's,
# and by the figures themselves for their titles. A caption written twice is a
# caption that will eventually say two different things.

#: ``key -> (label, caption)`` for every figure with a fixed name.
_PROSE: dict[str, tuple[str, str]] = {
    "measure_agreement": (
        "Agreement between measures of activity",
        "Spearman correlation between the values each measure of activity gives "
        "for the same metric, over the recordings both could measure. High means "
        "the two measures rank the recordings alike, so a comparison built on "
        "one would rank them the same way on the other; near zero means the "
        "metric is measuring a different thing under each.",
    ),
    "measure_differences": (
        "How far the values move with the measure",
        "The paired shift in each metric when the same recordings are measured "
        "the other way, in pooled standard deviations, tested within recording. "
        "Filled dots survive FDR correction. A large shift is expected — an "
        "event network and a correlation network are on different scales — and "
        "is only a problem when the conclusion moves with it.",
    ),
    "measure_concordance": (
        "Would the conclusion have been the same?",
        "Each metric's group and age effect measured one way against the same "
        "effect measured the other. Points on the dashed identity line are "
        "conclusions that do not depend on how activity was measured; points "
        "off it, and especially in an off-diagonal quadrant, are conclusions "
        "that do. Colour is whether both measures called the effect "
        "significant, one did, or neither; the disagreements are named.",
    ),
    "measure_decoding": (
        "Decoding performance by measure of activity",
        "The best decoder trained on each measure's own features, against "
        "chance. Answers which measure carries the most information about the "
        "target — the practical counterpart of the concordance figure.",
    ),
    "trajectories": (
        "Trajectories of the top metrics",
        "Mean ± SEM against age for the metrics with the strongest age or "
        "genotype effects — the data behind the top rows of the effect heatmap.",
    ),
    "correlation": (
        "Feature correlation matrix",
        "Every metric against every other, ordered by hierarchical clustering on "
        "correlation distance so blocks of redundant metrics are adjacent. The "
        "effective dimensionality printed on it is how many independent "
        "measurements the set is worth.",
    ),
    "correlation_by_group_age": (
        "Correlation by group and age",
        "The same matrix computed separately within each group and age, in the "
        "pooled ordering, so a block that tightens or loosens over development "
        "shows as a change in one place.",
    ),
    "dimensionality": (
        "Feature-space dimensionality",
        "Principal-component scree and cumulative curve: how many components it "
        "takes to account for the metric set.",
    ),
    "decoding_performance": (
        "Decoding performance",
        "Held-out balanced accuracy per classifier, one point per fold, against "
        "chance and the 95th centile of a label-permutation null. Whole cultures "
        "are held out, so a culture never appears in both training and test.",
    ),
    "decoding_confusion": (
        "Confusion matrices",
        "Row-normalised confusion per classifier — recall for each true class, "
        "with raw counts in brackets.",
    ),
    "decoding_importance": (
        "Decoding feature importance",
        "Held-out permutation importance: how much balanced accuracy each "
        "classifier loses when one feature is shuffled in the test fold.",
    ),
    "lda": (
        "Discriminant projection",
        "Recordings on their first two discriminant axes. Fitted on all the "
        "data, so the separation shown is optimistic — the held-out number is on "
        "the decoding-performance figure.",
    ),
    "decoding_by_age": (
        "Separability across age",
        "Genotype decoding accuracy computed separately at each age — when in "
        "development the groups become, or stop being, distinguishable.",
    ),
    "shapley_by_age": (
        "What carries the signal, by age",
        "Each feature's Shapley share of how far the decoder gets above chance, "
        "computed separately within every age. A column sums to that age's "
        "decodability, so it is a partition of what was there to be decoded; "
        "negative means the feature cost the decoder accuracy at that age. "
        "Redundant metrics are collapsed to one representative each first, "
        "by a rule that never looks at the labels.",
    ),
    "family_contributions": (
        "Activity vs correlation vs topology",
        "What kind of feature carries the genotype difference at each age: how "
        "much the cells fire, how strongly they are correlated, or how that "
        "correlation is arranged. Each family is one player in the "
        "decomposition, so metrics that duplicate each other inside a family "
        "cost it nothing, and the bars at one age sum to that age's "
        "decodability.",
    ),
    "family_alone_vs_unique": (
        "Does each family carry its own signal?",
        "Per family and age: what it achieves on its own, against what is lost "
        "when it is removed from the full set. A family with a large 'alone' "
        "and a 'unique' at zero adds nothing the others do not already carry — "
        "the test of whether an apparent difference in network organisation is "
        "more than a difference in firing and correlation. Where 'unique' "
        "exceeds 'alone' the families are complementary: that one is worth "
        "more in company than by itself.",
    ),
    "shapley_across_ages": (
        "What carries the signal, across age",
        "The same shares read along the age axis, over the total they "
        "partition. A share falling can mean the feature stopped mattering or "
        "that nothing was decodable at that age; the upper panel separates "
        "those two.",
    ),
    "regression_performance": (
        "Regression performance",
        "Held-out R² per model, one point per fold, with cultures held out whole.",
    ),
    "variance_decomposition": (
        "Variance decomposition",
        "Each feature's share of the explained variance. The bar is its Shapley "
        "value (the shares sum to the model's R²); the open circle is what it "
        "explains alone, and the tick what only it explains. A tall bar with a "
        "floor at zero is a feature working through a measurement it shares with "
        "others.",
    ),
    "sweep_by_group": (
        "Topology vs density, by group",
        "Each topology metric measured on networks thresholded to a common "
        "proportion of edges, from 2% to 40%, one line per group. Curves that "
        "lie on top of each other mean a difference seen at the recordings' own "
        "densities was density, not organisation; curves that stay apart across "
        "the range are a topology difference that survives the control. Binary "
        "at each density, so connection strength is removed too.",
    ),
    "sweep_by_age": (
        "Topology vs density, by age",
        "The same sweep split by age instead of group — how organisation "
        "changes over development once density is held fixed, rather than "
        "moving with it.",
    ),
    "topology_controlled": (
        "Does topology carry its own signal?",
        "The family decomposition run twice: once with network topology as "
        "step 4 measured it, once with topology represented only by metrics "
        "taken at matched connection density and matched node count. Activity "
        "and correlation strength stay uncontrolled in both, since they are "
        "what topology is being tested against. The 'unique' panel is the "
        "answer — if controlling topology does not lift it off zero, topology "
        "is redundant with activity and coupling rather than mismeasured.",
    ),
    "size_control": (
        "Controlling for network size",
        "How many connected nodes each recording had, against the common size "
        "every network was reduced to, and what fraction of each group survived "
        "that cut. Recordings below the line cannot be subsampled up and are "
        "dropped, and smallness is not spread evenly across groups — "
        "if the retention bars are uneven, the size confound has been traded "
        "for a selection one rather than removed.",
    ),
    "selection_check": (
        "Do the group differences survive a stricter size cut?",
        "Each group difference measured over every swept recording (open "
        "marker) and over only those clearing a higher node count (filled). "
        "Nothing is re-swept between the two, so the movement is the cohort "
        "changing rather than the measurement. A long line marks a difference "
        "that is partly about which recordings were big enough to keep, and "
        "should not be quoted from one subsample target alone.",
    ),
    "adjusted_effects": (
        "Effects holding firing rate (and more) fixed",
        "Each metric's age effect and genotype contrasts from the 5A model, "
        "unadjusted and again with each set of covariates added, joined by a "
        "line. A dot that moves to zero was carried by the covariate; one that "
        "stays put is an effect beyond it. Filled dots survive FDR correction. "
        "Shown are the metrics with a significant unadjusted effect; "
        "adjusted_effects.csv has them all. The legend gives how much of each "
        "set's covariates age and genotype explain: when that is high, the "
        "model cannot tell the two apart, and an effect that disappears is "
        "undecided rather than absent.",
    ),
    "control_effects": (
        "Age and genotype effects, before and after the controls",
        "Every swept metric's age effect and genotype contrasts, measured as "
        "step 4 measured them and again on the density- and size-controlled "
        "features, joined by a line. An effect that collapses toward zero was "
        "a statement about how dense or how large the networks were rather "
        "than about their organisation; one that holds its position survived "
        "the control. Filled markers survive FDR correction. Where a sweep "
        "with subsampling switched off was also run, the step from matched "
        "density to matched density and size is the node-subsampling effect "
        "on its own.",
    ),
    "genotype_effect_by_age": (
        "Genotype differences at each age, before and after the controls",
        "The genotype contrasts again, but measured separately at each age "
        "rather than pooled over the timecourse, so a difference that only "
        "appears late — or one that only appears before the control — is "
        "visible as a shape rather than as a single number. Hedges' g from a "
        "Welch t-test at each age, with filled markers surviving FDR "
        "correction; this is not the mixed model's standardised beta and the "
        "two are never drawn on one axis.",
    ),
    "metric_values": (
        "The metrics themselves, under each level of control",
        "Mean and SEM of every swept metric against age, one line per group, "
        "repeated for each level of control. An effect size says how far apart "
        "two groups are in units of their own spread and nothing about what "
        "either group measured; this says what they measured. The controlled "
        "columns share a y axis so the subsampling step can be read directly, "
        "while the uncontrolled column is a different measurement of the same "
        "quantity and is scaled on its own.",
    ),
    "sweep_context": (
        "Reading the density sweep",
        "The densities the recordings actually have, against the range the "
        "sweep imposes, and how much of the network survives each threshold. "
        "Both are needed to read the sweep: differing observed densities are "
        "what makes it necessary, and a largest component well below 1 marks "
        "where path length stops being trustworthy.",
    ),
    "observed_vs_predicted": (
        "Observed vs predicted",
        "Out-of-fold predictions against the truth for the best model, jittered "
        "along the observed axis because ages are a handful of discrete values.",
    ),
    "celltype_inventory": (
        "Cell-type labels by culture and age",
        "How many cells carry a call for each marker, per culture (rows, "
        "coloured by group) and age. A dot's area is the number of labelled "
        "cells and its colour the percentage called positive, so a mosaic "
        "culture is one with pale dots between the two ends. "
        "Read this first: it is what every cell-type analysis can and cannot "
        "draw on.",
    ),
    "cell_autonomy": (
        "Is the genotype difference the cell's own?",
        "The cartoons above the panels show the two comparisons. "
        "Each point is a feature, numbered as in the key and coloured by "
        "family (activity, correlation strength, topology); filled points have "
        "a cell-autonomous difference at FDR < 0.05. "
        "Horizontal: the difference between cells of "
        "the mutant and the healthy cultures. Vertical: the difference between "
        "marker- and marker+ cells sharing one mosaic culture, and so one "
        "network. On the diagonal the difference travels with the cell "
        "(cell-autonomous); on the horizontal axis neighbours are alike and the "
        "difference belongs to the network. Mixed models with recordings nested "
        "in cultures, and cells too in the tracked version; bars are 95% CIs.",
    ),
    "mosaic_effects": (
        "Mosaic contrasts per feature",
        "The four contrasts the mosaic allows, plus how the cell-autonomous gap "
        "changes per week of age, in pooled-SD units of each (log-scaled where "
        "skewed) feature. The two environment columns ask how a cell of a given "
        "marker state changes when its network does; together they add up to "
        "the genotype column less the cell-autonomous one.",
    ),
    "mosaic_paired": (
        "Within-recording differences",
        "Marker- minus marker+ mean in each mosaic recording, for the features "
        "with the strongest pooled cell-autonomous effect. One dot per "
        "recording, coloured by culture, so the consistency of the sign across "
        "dishes is visible rather than taken on trust from a pooled estimate.",
    ),
    "mosaic_ko_scores": (
        "Where mosaic cells fall between the genotypes",
        "A logistic model learns to tell cells of the mutant culture from those "
        "of the healthy one (held-out cultures give its AUC), then scores every "
        "mosaic cell. Left: the score per class. Right: each mosaic recording's "
        "marker+ and marker- means, joined. If the genotype difference were "
        "cell-autonomous, marker- cells would sit with the mutant culture and "
        "marker+ with the healthy one.",
    ),
    "mosaic_by_age": (
        "Cell-autonomous difference by age",
        "Marker- minus marker+ within the mosaic cultures, fitted separately at "
        "each age, with the number of mosaic cultures under each column. Stars "
        "are FDR-corrected across features within an age.",
    ),
    "mosaic_decoding": (
        "Decoding marker state within the mosaic",
        "Can a cell's marker state be read from its activity and network role, "
        "relative to the other cells of its own recording? Features are z-scored "
        "within each recording, whole cultures are held out, and the null "
        "shuffles labels within each recording. Right: which features the "
        "decoder leans on.",
    ),
    "mosaic_trajectories": (
        "Trajectories by cell class",
        "The four classes of cell across age for the features with the "
        "strongest cell-autonomous effect: culture means, then mean ± SEM across "
        "cultures. The mosaic group's two classes share its colour; marker- is "
        "dashed with open markers.",
    ),
    "subnetwork_summary": (
        "Same-type preference (segregation), against shuffled labels",
        "For each marker, whether cells connect preferentially to their own "
        "type: segregation (within-type minus between-type weight) beyond each "
        "cell's overall strength, also corrected for distance and uncorrected, "
        "and the within- and between-type weights behind it. Each statistic is "
        "a z-score against shuffling the labels among the same cells, averaged "
        "over recordings with a random intercept per culture; error bars are "
        "95% CIs, stars FDR-corrected across statistics. Whether one type's own "
        "network is special is 5H4.",
    ),
    "subnetwork_by_age": (
        "Segregation across age",
        "The three segregation scores (strength-corrected, also "
        "distance-corrected, uncorrected) per recording across age, with each "
        "group's mean and 95% CI. Zero is what shuffled labels give.",
    ),
    "subnetwork_blocks": (
        "Connection weight within and between cell types",
        "Mean connection weight between two cells of the same type and between "
        "cells of different types, per group across age, in the network's own "
        "units: the raw values behind the segregation z-scores.",
    ),
    "subnetwork_metric_z": (
        "{marker}+ and {marker}- networks: metrics against same-size cell sets",
        "The step-4 network metrics recomputed on the {marker}+ cells' own "
        "network and the {marker}- cells' (each type's cells and the connections "
        "among them), and on the difference between the two. Each recording's "
        "value is a z against the same labels shuffled among the same cells, "
        "which keeps both group sizes, so a type's network stands out only if "
        "it differs by more than its size alone predicts. Mean z per group, "
        "pooled over age, with a random intercept per culture.",
    ),
    "subnetwork_metric_values": (
        "{marker}+ and {marker}- networks: metrics across age",
        "The same metrics' raw values on the {marker}+ and {marker}- networks, "
        "per group across age, each metric's two panels on one y-axis. These "
        "move with how many cells each type has as well as with how they are "
        "wired; 5H4 is the size-matched comparison.",
    ),
}

#: ``key -> filename stem``. Separate from :data:`_PROSE` because the effect
#: heatmaps' stems carry their test family and so are built, not looked up.
#:
#: The digit after the step letter is what makes an output folder, and the HTML
#: report that lists it, read in the order the analysis is meant to be read.
#: Both sort by filename, and alphabetical order would otherwise open the
#: decoding section on the per-age breakdown and the comparisons section on
#: DIV 14 rather than on the model over all of them.
_FILENAMES: dict[str, str] = {
    "trajectories": "5A3_trajectories_top_metrics",
    "adjusted_effects": "5A4_adjusted_effects",
    "correlation": "5B1_feature_correlation",
    "correlation_by_group_age": "5B2_feature_correlation_by_group_age",
    "dimensionality": "5B3_feature_dimensionality",
    "decoding_performance": "5C1_decoding_performance",
    "decoding_confusion": "5C2_decoding_confusion",
    "decoding_importance": "5C3_decoding_feature_importance",
    "lda": "5C4_lda_projection",
    "decoding_by_age": "5C5_decoding_by_age",
    "shapley_by_age": "5C6_genotype_shapley_by_age",
    "shapley_across_ages": "5C7_genotype_shapley_across_ages",
    "family_contributions": "5C8_feature_family_contributions",
    "family_alone_vs_unique": "5C9_feature_family_alone_vs_unique",
    "regression_performance": "5D1_regression_performance",
    "variance_decomposition": "5D2_variance_decomposition",
    "observed_vs_predicted": "5D3_observed_vs_predicted",
    "sweep_by_group": "5E1_density_sweep_by_group",
    "sweep_by_age": "5E2_density_sweep_by_age",
    "sweep_context": "5E3_density_sweep_context",
    "topology_controlled": "5E4_topology_controlled",
    "size_control": "5E5_size_control",
    "selection_check": "5E6_selection_check",
    "control_effects": "5E7_control_effects",
    "genotype_effect_by_age": "5E8_genotype_effect_by_age",
    "metric_values": "5E9_metric_values_by_control",
    "measure_agreement": "5F1_measure_agreement",
    "measure_differences": "5F2_measure_differences",
    "measure_concordance": "5F3_measure_concordance",
    "measure_decoding": "5F4_measure_decoding",
    "celltype_inventory": "5G1_celltype_inventory",
    "cell_autonomy": "5G2_mosaic_cell_autonomy",
    "mosaic_effects": "5G3_mosaic_contrasts",
    "mosaic_paired": "5G4_mosaic_within_recording",
    "mosaic_ko_scores": "5G5_mosaic_ko_scores",
    "mosaic_by_age": "5G6_mosaic_cell_autonomy_by_age",
    "mosaic_decoding": "5G7_mosaic_decoding",
    "mosaic_trajectories": "5G8_mosaic_trajectories",
    "subnetwork_summary": "5H1_subnetwork_summary",
    "subnetwork_by_age": "5H2_subnetwork_by_age",
    "subnetwork_blocks": "5H3_subnetwork_blocks",
}

#: Filename stems for the effect heatmaps: the pooled mixed model first, then
#: one per age.
_EFFECTS_POOLED_STEM = "5A1_effects_mixed-model"
_EFFECTS_PER_AGE_STEM = "5A2_effects_group-at-age-{age}"

#: Figures drawn once per cell-type marker: ``key -> filename stem``, the
#: marker appended. The figure's key is ``<key>_<marker>``.
_PER_MARKER: dict[str, str] = {
    "subnetwork_metric_z": "5H4_subnetwork_metrics_vs_size",
    "subnetwork_metric_values": "5H5_subnetwork_metrics_by_age",
}

#: Which analysis each figure belongs to, for grouping in a UI.
_GROUPS: dict[str, str] = {
    "trajectories": "comparisons",
    "adjusted_effects": "comparisons",
    "correlation": "correlation",
    "correlation_by_group_age": "correlation",
    "dimensionality": "correlation",
    "decoding_performance": "decoding",
    "decoding_confusion": "decoding",
    "decoding_importance": "decoding",
    "lda": "decoding",
    "decoding_by_age": "decoding",
    "shapley_by_age": "decoding",
    "shapley_across_ages": "decoding",
    "family_contributions": "decoding",
    "family_alone_vs_unique": "decoding",
    "regression_performance": "regression",
    "variance_decomposition": "regression",
    "observed_vs_predicted": "regression",
    "sweep_by_group": "density",
    "sweep_by_age": "density",
    "sweep_context": "density",
    "topology_controlled": "density",
    "size_control": "density",
    "selection_check": "density",
    "control_effects": "density",
    "genotype_effect_by_age": "density",
    "metric_values": "density",
    "measure_agreement": "measures",
    "measure_differences": "measures",
    "measure_concordance": "measures",
    "measure_decoding": "measures",
    "celltype_inventory": "celltype",
    "cell_autonomy": "celltype",
    "mosaic_effects": "celltype",
    "mosaic_paired": "celltype",
    "mosaic_ko_scores": "celltype",
    "mosaic_by_age": "celltype",
    "mosaic_decoding": "celltype",
    "mosaic_trajectories": "celltype",
    "subnetwork_summary": "subnetwork",
    "subnetwork_by_age": "subnetwork",
    "subnetwork_blocks": "subnetwork",
    "subnetwork_metric_z": "subnetwork",
    "subnetwork_metric_values": "subnetwork",
}

_EFFECTS_POOLED = (
    "Effect sizes — age and genotype",
    "Every metric against every term of the mixed model, coloured by effect size "
    "and starred where it survives FDR correction. Rows are ordered by their "
    "largest effect. The model carries a random intercept per culture, because "
    "a culture imaged at several ages contributes several rows.",
)

_EFFECTS_PER_AGE = (
    "Effect sizes — genotype at DIV {age:g}",
    "Genotype contrasts within one age, where each culture contributes a single "
    "recording and no mixed model is needed. Colour is the standardised "
    "difference, stars are FDR-corrected significance.",
)


def _fixed(key: str) -> StatsFigure:
    label, caption = _PROSE[key]
    return StatsFigure(key=key, label=label, group=_GROUPS[key],
                       filename=_FILENAMES[key], caption=caption)


def stats_figures(results: StatsResults) -> list[StatsFigure]:
    """Which figures *these* results can actually produce.

    Derived from the results rather than fixed, because two of the entries
    depend on the run: the effect heatmap exists once per test family (one
    pooled, one per age), and several figures are absent when their analysis
    was switched off or found nothing to draw.
    """
    out: list[StatsFigure] = []

    comp = results.comparisons
    if comp is not None and not comp.table.empty:
        families = [f for f in comp.table["Family"].dropna().unique()
                    if f == "mixed-model" or str(f).startswith("group-at-age")]
        # Pooled model first, then the per-age cross-sections in age order.
        families.sort(key=lambda f: (f != "mixed-model", _age_of(f)))
        for family in families:
            safe = str(family).replace(" ", "-")
            if family == "mixed-model":
                label, caption = _EFFECTS_POOLED
                stem = _EFFECTS_POOLED_STEM
            else:
                label = _EFFECTS_PER_AGE[0].format(age=_age_of(family))
                caption = _EFFECTS_PER_AGE[1]
                stem = _EFFECTS_PER_AGE_STEM.format(age=f"{_age_of(family):g}")
            out.append(StatsFigure(key=f"effects_{safe}", label=label,
                                   group="comparisons",
                                   filename=stem, caption=caption))
        if _trajectory_metrics(results):
            out.append(_fixed("trajectories"))
    adjusted = results.adjusted
    if (adjusted is not None and not adjusted.empty
            and (adjusted["Adjustment"] != "none").any()) or (
            results.adjust_live and comp is not None and not comp.table.empty
            and _live_sets(results)):
        out.append(_fixed("adjusted_effects"))

    if results.correlation is not None:
        out.append(_fixed("correlation"))
        if getattr(results.correlation, "per_cell", None):
            out.append(_fixed("correlation_by_group_age"))
        out.append(_fixed("dimensionality"))

    dec = results.decoding
    if dec is not None and not dec.scores.empty:
        out.append(_fixed("decoding_performance"))
        if dec.confusion:
            out.append(_fixed("decoding_confusion"))
        if not dec.importance.empty:
            out.append(_fixed("decoding_importance"))
    if results.lda:
        out.append(_fixed("lda"))
    if results.by_age is not None and not results.by_age.empty:
        out.append(_fixed("decoding_by_age"))
    shapley = results.shapley
    if shapley is not None and not shapley.table.empty:
        out.append(_fixed("shapley_by_age"))
        # The across-age view needs at least two ages to be a trajectory.
        if shapley.table["DIV"].nunique() > 1:
            out.append(_fixed("shapley_across_ages"))
    families = results.families
    if families is not None and not families.table.empty:
        out.append(_fixed("family_contributions"))
        if families.table["DIV"].nunique() > 1:
            out.append(_fixed("family_alone_vs_unique"))

    sweep = results.sweep
    if sweep is not None and not getattr(sweep, "labelled", pd.DataFrame()).empty:
        out.append(_fixed("sweep_by_group"))
        if sweep.labelled[sweep.age_col].nunique() > 1:
            out.append(_fixed("sweep_by_age"))
        if not sweep.observed.empty:
            out.append(_fixed("sweep_context"))
            # Only when size was actually controlled: with no target there is
            # no line to draw and nothing was dropped for being too small.
            if sweep.n_nodes is not None:
                out.append(_fixed("size_control"))
    if getattr(results.sweep_selection, "ran", False):
        out.append(_fixed("selection_check"))
    effects = results.control_effects
    if effects is not None and not effects.empty:
        out.append(_fixed("control_effects"))
        if "Scope" in effects.columns and (effects["Scope"] == "per-age").any():
            out.append(_fixed("genotype_effect_by_age"))
    measured = results.control_values
    if measured is not None and not measured.empty:
        out.append(_fixed("metric_values"))
    if (results.families is not None and results.families_controlled is not None
            and not results.families_controlled.table.empty):
        out.append(_fixed("topology_controlled"))

    measures = results.measures
    if measures is not None and getattr(measures, "ran", False):
        out.append(_fixed("measure_agreement"))
        if not measures.differences.empty:
            out.append(_fixed("measure_differences"))
        if not measures.concordance.empty:
            out.append(_fixed("measure_concordance"))
        if not measures.decoding.empty:
            out.append(_fixed("measure_decoding"))

    reg = results.regression
    if reg is not None and not reg.scores.empty:
        out.append(_fixed("regression_performance"))
        if reg.decomposition is not None and not reg.decomposition.empty:
            out.append(_fixed("variance_decomposition"))
        out.append(_fixed("observed_vs_predicted"))

    mosaic = results.mosaic
    if mosaic is not None:
        if not mosaic.inventory.empty:
            out.append(_fixed("celltype_inventory"))
        if mosaic.ran:
            contrasts = set(mosaic.effects["Contrast"])
            if "genotype" in contrasts:
                out.append(_fixed("cell_autonomy"))
            out.append(_fixed("mosaic_effects"))
            if not mosaic.paired.empty:
                out.append(_fixed("mosaic_paired"))
            if not mosaic.scores.empty:
                out.append(_fixed("mosaic_ko_scores"))
            if mosaic.effects["Scope"].str.startswith("DIV").any():
                out.append(_fixed("mosaic_by_age"))
            if not mosaic.decoding.empty:
                out.append(_fixed("mosaic_decoding"))
            if not mosaic.trajectories.empty:
                out.append(_fixed("mosaic_trajectories"))

    subnet = results.subnetworks
    if subnet is not None and subnet.ran:
        if not subnet.effects.empty:
            out.append(_fixed("subnetwork_summary"))
        out.append(_fixed("subnetwork_by_age"))
        out.append(_fixed("subnetwork_blocks"))
        from meanap.stats.subnetwork_plots import suite_markers

        for key, table in (("subnetwork_metric_z", "suite_effects"),
                           ("subnetwork_metric_values", "suite")):
            for marker in suite_markers(subnet, table):
                out.append(_per_marker(key, marker))
    return out


def _per_marker(key: str, marker: str) -> StatsFigure:
    label, caption = _PROSE[key]
    return StatsFigure(key=f"{key}_{marker}", label=label.format(marker=marker),
                       group=_GROUPS[key], filename=f"{_PER_MARKER[key]}_{marker}",
                       caption=caption.format(marker=marker))


def _split_marker(key: str) -> tuple[str, str] | None:
    """``(figure key, marker)`` for a per-marker figure's key, else ``None``."""
    for base in _PER_MARKER:
        if key.startswith(base + "_"):
            return base, key[len(base) + 1:]
    return None


def report_patterns() -> list[tuple[str, str, str]]:
    """``(filename regex, title, caption)`` for every figure the step can write.

    For the HTML report, which walks an output folder and has no results object
    to enumerate from — it sees only filenames. The regexes match a stem plus
    any image extension, since the step's ``fig_ext`` is configurable.
    """
    ext = r"\.(?:png|jpe?g|svg|pdf)$"
    out = [
        (rf"^{_EFFECTS_POOLED_STEM}{ext}", *_EFFECTS_POOLED),
        (r"^5A2_effects_group-at-age-(?P<age>[\d.]+)" + ext,
         "Effect sizes — genotype at DIV {age}", _EFFECTS_PER_AGE[1]),
    ]
    for key, stem in _FILENAMES.items():
        label, caption = _PROSE[key]
        out.append((rf"^{stem}{ext}", label, caption))
    for key, stem in _PER_MARKER.items():
        label, caption = _PROSE[key]
        out.append((rf"^{stem}_(?P<marker>[^.]+){ext}", label, caption))
    return out


def _age_of(family) -> float:
    """The DIV a ``group-at-age-<n>`` family refers to; ``-1`` for the pooled one."""
    text = str(family)
    if not text.startswith("group-at-age-"):
        return -1.0
    try:
        return float(text.rsplit("-", 1)[1])
    except ValueError:
        return -1.0


def _trajectory_metrics(results: StatsResults, limit: int | None = None) -> list[str]:
    """Metrics for the trajectory figure: those with the strongest effects.

    Ranked by each metric's smallest FDR-corrected p-value across the mixed
    model's terms, which is the same ordering the effect heatmap's rows carry.
    """
    comp = results.comparisons
    if comp is None or comp.table.empty:
        return []
    rows = comp.table[(comp.table["Family"] == "mixed-model")
                      & comp.table["PValueFDR"].notna()]
    if rows.empty:
        return []
    ranked = rows.groupby("Metric")["PValueFDR"].min().sort_values().index.tolist()
    keep = limit if limit is not None else results.n_trajectory_metrics
    return [m for m in ranked if m in results.dataset.table.columns][:keep]


# ── drawing ──────────────────────────────────────────────────────────────────

#: Mosaic figure key -> drawing function in :mod:`meanap.stats.celltype_plots`.
_MOSAIC_DRAW = {
    "celltype_inventory": "plot_celltype_inventory",
    "cell_autonomy": "plot_cell_autonomy",
    "mosaic_effects": "plot_mosaic_effects",
    "mosaic_paired": "plot_paired_differences",
    "mosaic_ko_scores": "plot_ko_scores",
    "mosaic_by_age": "plot_mosaic_by_age",
    "mosaic_decoding": "plot_mosaic_decoding",
    "mosaic_trajectories": "plot_mosaic_trajectories",
}
#: Sub-network figure key -> drawing function in
#: :mod:`meanap.stats.subnetwork_plots`. All three colour by group.
_SUBNETWORK_DRAW = {
    "subnetwork_summary": "plot_subnetwork_summary",
    "subnetwork_by_age": "plot_subnetwork_by_age",
    "subnetwork_blocks": "plot_subnetwork_blocks",
}

#: The ones that colour by group and so take the run's colour scheme.
_MOSAIC_SCHEMED = frozenset({"celltype_inventory", "cell_autonomy",
                             "mosaic_ko_scores", "mosaic_trajectories"})

def draw_stats_figure(
    results: StatsResults, key: str, out_path: Path | str, *, scheme=None,
) -> Path | None:
    """Draw one catalogued figure to *out_path*, or return ``None`` if it has no data.

    ``None`` rather than an exception for an empty figure: a metric that is
    all-missing, or an analysis that found nothing to plot, is an ordinary
    outcome and the caller's other figures should still be drawn.
    """
    return _draw_stats_figure(results, key, out_path, scheme=scheme)


def _live_sets(results: StatsResults) -> tuple[str, ...]:
    """The presets a live 5A4 starts from: the defaults this run can resolve,
    else every preset it can. Empty when nothing can be held fixed — a run
    with no firing-rate, size or bursting columns, where 5A4 is not offered."""
    from meanap.stats.adjustment import DEFAULT_SETS, PRESETS, resolve_sets

    for specs in (DEFAULT_SETS, tuple(PRESETS)):
        sets, _ = resolve_sets(results.dataset, specs)
        if sets:
            return tuple(s.name for s in sets)
    return ()


def _draw_stats_figure(
    results: StatsResults, key: str, out_path: Path | str, *, scheme=None,
) -> Path | None:
    from meanap.pipeline.palette import DEFAULT_SCHEME
    from meanap.stats import plots

    scheme = scheme or DEFAULT_SCHEME
    out_path = Path(out_path)
    ds = results.dataset

    if key.startswith("effects_"):
        family = key[len("effects_"):]
        # The figure wears the catalogue's own label rather than the test
        # family's internal name: "mixed-model" is what the code calls it, not
        # what a reader needs printed across the top of the plot.
        label = next((f.label for f in stats_figures(results) if f.key == key), None)
        return plots.plot_effect_heatmap(
            results.comparisons.table, out_path, family=family, title=label)
    if key == "trajectories":
        return plots.plot_metric_trajectories(
            ds, _trajectory_metrics(results), out_path, scheme=scheme,
            title="Metrics with the strongest age or group effects")
    if key == "correlation":
        return plots.plot_correlation_matrix(
            results.correlation, out_path, labeller=ds.label)
    if key == "correlation_by_group_age":
        return plots.plot_correlation_grid(
            results.correlation, out_path, labeller=ds.label)
    if key == "dimensionality":
        return plots.plot_pca_variance(results.correlation, out_path)
    if key == "decoding_performance":
        return plots.plot_decoding_scores(results.decoding, out_path)
    if key == "decoding_confusion":
        return plots.plot_confusion(results.decoding, out_path)
    if key == "decoding_importance":
        return plots.plot_decoding_importance(results.decoding, out_path)
    if key == "lda":
        return plots.plot_lda_projection(results.lda, out_path, scheme=scheme)
    if key == "decoding_by_age":
        return plots.plot_decoding_by_age(results.by_age, out_path, scheme=scheme)
    if key == "shapley_by_age":
        return plots.plot_shapley_by_age(results.shapley, out_path)
    if key == "shapley_across_ages":
        return plots.plot_shapley_across_ages(results.shapley, out_path)
    if key == "family_contributions":
        return plots.plot_family_contributions(results.families, out_path)
    if key == "family_alone_vs_unique":
        return plots.plot_family_alone_vs_unique(results.families, out_path)
    if key == "measure_agreement":
        return plots.plot_measure_agreement(results.measures, out_path)
    if key == "measure_differences":
        return plots.plot_measure_differences(results.measures, out_path)
    if key == "measure_concordance":
        return plots.plot_measure_concordance(results.measures, out_path)
    if key == "measure_decoding":
        return plots.plot_measure_decoding(results.measures, out_path, scheme=scheme)
    if key == "regression_performance":
        return plots.plot_regression_scores(results.regression, out_path)
    if key == "variance_decomposition":
        return plots.plot_variance_decomposition(results.regression, out_path)
    if key == "observed_vs_predicted":
        return plots.plot_observed_vs_predicted(
            results.regression, out_path, scheme=scheme)
    if key == "topology_controlled":
        return plots.plot_topology_controlled(
            results.families, results.families_controlled, out_path)
    if key == "size_control":
        sweep = results.sweep
        return plots.plot_size_control(
            sweep.observed, out_path, n_nodes=sweep.n_nodes,
            group_col=sweep.group_col, age_col=sweep.age_col, scheme=scheme)
    if key == "selection_check":
        return plots.plot_selection_check(results.sweep_selection, out_path)
    if key == "adjusted_effects":
        table = results.adjusted
        if (table is None or table.empty) and results.adjust_live:
            from meanap.stats.adjustment import adjusted_effects

            table = adjusted_effects(ds, _live_sets(results)).table
        return plots.plot_adjusted_effects(table, out_path, **(results.adjust_view or {}))
    if key == "control_effects":
        return plots.plot_control_effects(results.control_effects, out_path)
    if key == "genotype_effect_by_age":
        return plots.plot_genotype_effect_by_age(results.control_effects, out_path)
    if key == "metric_values":
        return plots.plot_metric_values(results.control_values, out_path,
                                        scheme=scheme)
    if key in _SUBNETWORK_DRAW:
        from meanap.stats import subnetwork_plots

        return getattr(subnetwork_plots, _SUBNETWORK_DRAW[key])(
            results.subnetworks, out_path, scheme=scheme)
    per_marker = _split_marker(key)
    if per_marker is not None:
        from meanap.stats import subnetwork_plots

        base, marker = per_marker
        draw = {"subnetwork_metric_z": subnetwork_plots.plot_subnetwork_metric_z,
                "subnetwork_metric_values": subnetwork_plots.plot_subnetwork_metric_values}
        return draw[base](results.subnetworks, out_path, marker=marker, scheme=scheme)
    if key in _MOSAIC_DRAW:
        from meanap.stats import celltype_plots

        draw = getattr(celltype_plots, _MOSAIC_DRAW[key])
        kwargs = {"scheme": scheme} if key in _MOSAIC_SCHEMED else {}
        return draw(results.mosaic, out_path, **kwargs)
    if key in ("sweep_by_group", "sweep_by_age", "sweep_context"):
        sweep = results.sweep
        if key == "sweep_context":
            return plots.plot_density_context(
                sweep.observed, sweep.labelled, out_path,
                densities=sweep.densities, group_col=sweep.group_col,
                age_col=sweep.age_col, scheme=scheme)
        by_group = key == "sweep_by_group"
        column = sweep.group_col if by_group else sweep.age_col
        levels = (list(pd.unique(sweep.labelled[column].dropna())) if by_group
                  else sorted(pd.unique(sweep.labelled[column].dropna())))
        colours = dict(zip(
            levels,
            scheme.groups(len(levels)) if by_group else scheme.ages(len(levels))))
        return plots.plot_density_sweep(
            sweep.labelled, out_path, split=column, metrics=sweep.metrics,
            colours=colours,
            title=("Topology at matched density, by group" if by_group
                   else "Topology at matched density, by age"))
    raise ValueError(
        f"Unknown statistics figure {key!r}; expected one of "
        f"{[f.key for f in stats_figures(results)]}")


# ── reading results back ─────────────────────────────────────────────────────

def _read(folder: Path, name: str) -> pd.DataFrame | None:
    path = folder / name
    if not path.exists():
        return None
    try:
        frame = pd.read_csv(path)
    except (OSError, ValueError, pd.errors.ParserError):
        return None
    return frame if not frame.empty else None


def load_results(folder: Path | str, dataset: StatsDataset, *, lag=None,
                 correlation_method: str = "spearman") -> StatsResults:
    """Rebuild a lag's :class:`StatsResults` from the CSVs the step wrote.

    *dataset* is the run's own metric table, which the figures that draw raw
    data (the trajectories) need and which the two recomputed analyses are
    derived from. A missing CSV simply leaves that analysis out, and
    :func:`stats_figures` then does not offer its figures — a results folder
    written with ``--only decoding`` yields a decoding-only catalogue.
    """
    folder = Path(folder)
    results = StatsResults(dataset=dataset, lag=lag, source="stored")

    comparisons = _read(folder, "comparisons.csv")
    if comparisons is not None:
        results.comparisons = ComparisonResults(table=comparisons)
    results.adjusted = _read(folder, "adjusted_effects.csv")

    # Recomputed rather than read: deterministic, sub-second, and the only
    # alternative is inventing an on-disk format for a stack of matrices.
    if (folder / "feature_correlation.csv").exists():
        from meanap.stats.correlation import analyse_correlation

        results.correlation = analyse_correlation(
            dataset, method=correlation_method, lag=lag)

    scores = _read(folder, "decoding_scores.csv")
    if scores is not None:
        results.decoding = _load_decoding(folder, scores, dataset, lag)
    if (folder / "lda_projection.csv").exists():
        from meanap.stats.decoding import lda_projection

        results.lda = lda_projection(dataset) or None
    results.measures = _load_measures(folder)
    results.by_age = _read(folder, "decoding_by_age.csv")
    results.shapley = _load_shapley(folder)
    results.families = _load_families(folder)
    # The controlled decomposition travels as its own CSV and 5E4 is drawn from
    # the pair; without this the figure exists in a fresh run but vanishes as
    # soon as the results are read back from a folder or a bundle.
    results.families_controlled = _load_families(
        folder, "feature_family_contributions_controlled.csv")
    results.sweep = _load_sweep(folder, dataset)
    results.sweep_selection = _load_selection(folder)
    results.control_effects = _read(folder, "control_effects.csv")
    results.control_values = _read(folder, "control_metric_values.csv")

    reg_scores = _read(folder, "regression_scores.csv")
    if reg_scores is not None:
        results.regression = _load_regression(folder, reg_scores, dataset, lag)
    results.mosaic = _load_mosaic(folder)
    results.subnetworks = _load_subnetworks(folder, dataset)
    return results


def _load_subnetworks(folder: Path, dataset: StatsDataset):
    """The sub-network analysis, read back from its CSVs; ``None`` if it never ran."""
    from meanap.stats.subnetworks import STATISTICS, SubnetworkResults

    recordings = _read(folder, SubnetworkResults.FILES["recordings"])
    if recordings is None:
        return None
    res = SubnetworkResults(
        recordings=recordings,
        effects=_frame(folder, SubnetworkResults.FILES["effects"]),
        suite=_frame(folder, SubnetworkResults.SUITE_FILES["suite"]),
        suite_effects=_frame(folder, SubnetworkResults.SUITE_FILES["suite_effects"]))
    res.markers = list(pd.unique(recordings["Marker"]))
    res.group_order = [str(g) for g in pd.unique(dataset.table[dataset.group_col].dropna())]
    # Statistic keys a later version renamed would otherwise draw as blanks.
    res.recordings = recordings[recordings["Statistic"].isin(STATISTICS)]
    return res


def _load_mosaic(folder: Path):
    """The mosaic analysis, read back from its CSVs; ``None`` if it never ran."""
    from meanap.stats.celltypes import MosaicResults

    design = _read(folder, MosaicResults.FILES["design"])
    if design is None:
        return None
    res = MosaicResults()
    for attr, name in MosaicResults.FILES.items():
        setattr(res, attr, _frame(folder, name))
    return res


def _load_measures(folder: Path):
    """The cross-measure comparison, read back from its five CSVs.

    Rebuilt rather than recomputed because every number in it came from models
    that are gone by the time a viewer opens the folder — refitting them would
    be slow and, with a different random seed, would not necessarily agree with
    the figure beside it.
    """
    from meanap.stats.measures import MeasureComparison

    agreement = _read(folder, "measure_agreement.csv")
    if agreement is None:
        return None
    activities: list[str] = []
    for column in ("MeasureA", "MeasureB"):
        for value in agreement.get(column, pd.Series(dtype=str)).dropna():
            if str(value) not in activities:
                activities.append(str(value))
    pairs = sorted({(str(a), str(b)) for a, b in
                    zip(agreement["MeasureA"], agreement["MeasureB"])})
    return MeasureComparison(
        lag=agreement["Lag"].iloc[0] if "Lag" in agreement.columns else None,
        activities=activities, pairs=pairs, agreement=agreement,
        differences=_frame(folder, "measure_differences.csv"),
        effects=_frame(folder, "measure_effects.csv"),
        concordance=_frame(folder, "measure_concordance.csv"),
        decoding=_frame(folder, "measure_decoding.csv"),
    )


def _frame(folder: Path, name: str) -> pd.DataFrame:
    """:func:`_read`, but an absent table is an empty frame rather than ``None``."""
    frame = _read(folder, name)
    return frame if frame is not None else pd.DataFrame()


def _load_shapley(folder: Path):
    """Rebuild the per-age Shapley attribution from its two tables.

    Read rather than recomputed — unlike the correlation structure and the
    discriminant projection, this one costs a minute or two, which is well past
    what a viewer can do while someone waits for a figure.
    """
    from meanap.stats.decoding import ShapleyDecoding

    table = _read(folder, "genotype_shapley_by_age.csv")
    if table is None:
        return None
    totals = _read(folder, "genotype_shapley_totals.csv")
    clusters = _read(folder, "genotype_shapley_feature_clusters.csv")
    return ShapleyDecoding(
        table=table,
        totals=totals if totals is not None else pd.DataFrame(),
        clusters=clusters if clusters is not None else pd.DataFrame(),
        features=list(pd.unique(table["Feature"])),
    )


def _load_sweep(folder: Path, ds: StatsDataset):
    """Rebuild the density sweep from its CSVs.

    Read, never recomputed: the sweep is minutes of work over the adjacency
    matrices, which a results folder does not necessarily sit beside.
    """
    from meanap.stats.density_sweep import (
        SWEEP_METRICS, DensitySweep, attach_labels, cost_integrate,
    )

    curves = _read(folder, "density_sweep_curves.csv")
    if curves is None:
        return None
    observed = _read(folder, "density_sweep_observed.csv")
    integrated = _read(folder, "density_sweep_integrated.csv")
    metrics = tuple(m for m in SWEEP_METRICS if m in curves.columns)
    sweep = DensitySweep(
        curves=curves,
        integrated=integrated if integrated is not None
        else cost_integrate(curves, metrics=metrics),
        densities=tuple(sorted(curves["Density"].unique())),
        metrics=metrics,
        observed=observed if observed is not None else pd.DataFrame(),
        group_col=ds.group_col, age_col=ds.age_col,
    )
    sweep.labelled = attach_labels(curves, ds)
    if observed is not None and ds.group_col not in observed.columns:
        sweep.observed = attach_labels(observed, ds)
    # ``NNodesUsed`` is the target when subsampling and the recording's own
    # count otherwise, so a single distinct value that differs from ``NNodes``
    # recovers the target the run used.
    if observed is not None and {"NNodesUsed", "NNodes"} <= set(observed.columns):
        used = observed["NNodesUsed"].dropna()
        if used.nunique() == 1 and (observed["NNodes"] != used.iloc[0]).any():
            sweep.n_nodes = int(used.iloc[0])
    return sweep


def _load_selection(folder: Path):
    """Rebuild the selection check from its CSV.

    The cohort sizes are not stored - they are a property of the run, not of
    the comparison - so they come back as zero and the figure simply omits
    them. The threshold and the flags, which are what the figure needs, are
    columns.
    """
    from meanap.stats.density_sweep import SelectionCheck

    table = _read(folder, "density_sweep_selection_check.csv")
    if table is None or "GapAll" not in table.columns:
        return None
    threshold = (int(table["NodeThreshold"].iloc[0])
                 if "NodeThreshold" in table.columns else None)
    flagged = [(r.Metric, r.GroupA, r.GroupB)
               for r in table.itertuples() if bool(getattr(r, "Flagged", False))]
    return SelectionCheck(table=table, threshold=threshold, flagged=flagged)


def _load_families(folder: Path, name: str = "feature_family_contributions.csv"):
    """Rebuild a per-family attribution from its tables."""
    from meanap.stats.decoding import FamilyShapley

    table = _read(folder, name)
    if table is None:
        return None
    totals = _read(folder, "feature_family_totals.csv")
    membership = _read(folder, "feature_family_membership.csv")
    # Presentation order comes from the file, which the step wrote in the
    # canonical order; a set would lose it and reshuffle every figure.
    families = list(dict.fromkeys(table["Family"]))
    return FamilyShapley(
        table=table,
        totals=totals if totals is not None else pd.DataFrame(),
        membership=membership if membership is not None else pd.DataFrame(),
        families=families,
    )


def _load_decoding(folder: Path, scores: pd.DataFrame, ds: StatsDataset,
                   lag) -> DecodingResults:
    from sklearn.metrics import confusion_matrix

    predictions = _read(folder, "decoding_predictions.csv")
    importance = _read(folder, "decoding_feature_importance.csv")
    null = _read(folder, "decoding_permutation_null.csv")
    summary = _read(folder, "decoding_summary.csv")

    classes: list[str] = []
    confusion: dict = {}
    if predictions is not None:
        classes = sorted(set(predictions["True"].astype(str)))
        for model in predictions["Model"].unique():
            sub = predictions[predictions["Model"] == model]
            mat = confusion_matrix(sub["True"].astype(str),
                                   sub["Predicted"].astype(str), labels=classes)
            confusion[str(model)] = pd.DataFrame(mat, index=classes, columns=classes)

    chance = float(summary["Chance"].iloc[0]) if (
        summary is not None and "Chance" in summary.columns) else (
        1.0 / len(classes) if classes else float("nan"))
    # The target is not written as a column of its own; it is whichever
    # identifying column the predicted labels came from.
    target = ds.group_col
    if classes and set(classes) <= {str(a) for a in ds.ages}:
        target = ds.age_col

    return DecodingResults(
        scores=scores,
        predictions=predictions if predictions is not None else pd.DataFrame(),
        confusion=confusion,
        importance=importance if importance is not None else pd.DataFrame(),
        null=null if null is not None else pd.DataFrame(),
        features=list(ds.metrics), target=target, classes=classes, chance=chance,
        # Per *recording*, not per row: the predictions table stacks one block
        # per model, so its length is the recording count times the number of
        # models and would put the wrong n on every figure title.
        n_samples=int(predictions[ds.name_col].nunique())
        if predictions is not None and ds.name_col in predictions.columns else 0,
        n_groups=int(predictions[ds.culture_col].nunique())
        if predictions is not None and ds.culture_col in predictions.columns else 0,
        lag=lag,
    )


def _load_regression(folder: Path, scores: pd.DataFrame, ds: StatsDataset,
                     lag) -> RegressionResults:
    predictions = _read(folder, "regression_predictions.csv")
    importance = _read(folder, "regression_feature_importance.csv")
    decomposition = _read(folder, "variance_decomposition.csv")
    coefficients = _read(folder, "regression_coefficients.csv")

    # The full model's R² is not stored separately because the Shapley column
    # already sums to it exactly — that identity is the decomposition's
    # defining property, and re-deriving it here is a cheap check on the file.
    r2_full = float(decomposition["Shapley"].sum()) if decomposition is not None \
        else float("nan")
    features = list(decomposition["Feature"]) if decomposition is not None else []
    target = ds.age_col
    if coefficients is not None and "Feature" in coefficients.columns:
        named = set(coefficients["Feature"])
        missing = [m for m in ds.metrics if m not in named and m in ds.table.columns]
        # A metric excluded from its own predictors is the regression target.
        if len(missing) == 1:
            target = missing[0]

    return RegressionResults(
        scores=scores,
        predictions=predictions if predictions is not None else pd.DataFrame(),
        importance=importance if importance is not None else pd.DataFrame(),
        decomposition=decomposition if decomposition is not None else pd.DataFrame(),
        coefficients=coefficients if coefficients is not None else pd.DataFrame(),
        target=target, features=features, r2_full=r2_full,
        n_samples=int(predictions[ds.name_col].nunique())
        if predictions is not None and ds.name_col in predictions.columns else 0,
        n_groups=int(predictions[ds.culture_col].nunique())
        if predictions is not None and ds.culture_col in predictions.columns else 0,
        lag=lag,
    )


def available_lags(stats_root: Path | str) -> list[str]:
    """Analysis folders inside a ``5_StatsAndML`` directory, in the run's order.

    Normally one per lag (``1000mslag``, or ``all`` for a run with no lag axis).
    A CAT-NAP run that analysed several measures of activity nests them one
    level deeper — ``peaks/1000mslag``, and ``MeasureComparison/1000mslag`` for
    the comparison across measures — so the names returned are relative paths
    rather than plain folder names, and a caller joining one onto the root gets
    the right folder either way.
    """
    root = Path(stats_root)
    if not root.is_dir():
        return []
    names: list[str] = []
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        if any(entry.glob("*.csv")):
            names.append(entry.name)
            continue
        # A measure's folder holds no tables of its own, only one folder per
        # lag beneath it.
        names.extend(f"{entry.name}/{child.name}" for child in sorted(entry.iterdir())
                     if child.is_dir() and any(child.glob("*.csv")))
    return sorted(names, key=_lag_sort_key)


def _lag_sort_key(name: str):
    # Measure name first (so one measure's lags stay together), then the lag,
    # and the cross-measure comparison last — it is read after the measures it
    # compares, not between them.
    prefix, _, stem = str(name).rpartition("/")
    last = (1, "") if prefix == MEASURES_PREFIX else (0, prefix)
    digits = "".join(ch for ch in stem if ch.isdigit())
    return (*last, 0, int(digits)) if digits else (*last, 1, 0)


#: Folder name :mod:`meanap.stats.run` gives the cross-measure comparison. Kept
#: here as well so a reader of a results folder need not import the runner.
MEASURES_PREFIX = "MeasureComparison"
