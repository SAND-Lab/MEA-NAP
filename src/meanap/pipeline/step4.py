"""Step 4: network activity metrics, port of ``ExtractNetMet.m`` (see
``network_metrics.py`` for exactly which metrics are and aren't in scope,
and which are deterministic vs. dependent on a stochastic null model).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from meanap.network_plot import NetworkStyle

import numpy as np
import pandas as pd
from scipy.spatial.distance import pdist, squareform

from meanap.timescale import (
    timescale_folder, timescale_kind, timescale_folder_display,
)
from meanap.params import Params, active_spike_method
from meanap.pipeline import network_metrics as nm
from meanap.pipeline.cancellation import CancelCheck, check_cancel
from meanap.pipeline.channel_layout import (
    FROM_FILE_LAYOUT,
    get_coords_from_layout, layout_of, node_distances_in_pitches,
)
from meanap.pipeline.io import (
    find_raw_file, load_spike_times_npz, require_spike_method, resolve_duration_s,
    truncate_spike_times,
)
from meanap.pipeline.modularity import mod_consensus_cluster_iterate
from meanap.pipeline.nmf import cal_nmf
from meanap.pipeline.pca import PCA_NON_NODE_KEYS, binned_spike_counts, cal_pca
from meanap.pipeline.null_models import latmio_und_v2, randmio_und_v2
from meanap.pipeline.parallel import map_recordings
from meanap.pipeline.progress import RunProgress
from meanap.pipeline.plotting_step4 import (
    plot_circular_cartography_network, plot_circular_module_network,
    plot_connectivity_stats, plot_graph_metrics_by_node,
    plot_network_beside_field, plot_node_cartography, plot_spatial_network,
    plot_spatial_network_combined, plot_spatiotemporal_diagnostic,
)
from meanap.pipeline.resume import ADJM_SUFFIX, build_input_locator
from meanap.pipeline.rng import make_rng
from meanap.pipeline.spatiotemporal import (
    bin_event_times, spatiotemporal_metrics, temporal_autocorrelation,
)
from meanap.pipeline.verbosity import as_run_log, format_elapsed
from meanap.pipeline.spreadsheet import RecordingInfo, ground_spike_times_dict, parse_ground_electrodes


def _convert_numpy(obj):
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, dict):
        return {k: _convert_numpy(v) for k, v in obj.items()}
    if isinstance(obj, (np.floating,)):
        return float(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    return obj


def compute_network_metrics(
    adj_m: np.ndarray,
    spike_counts: np.ndarray,
    duration_s: float,
    min_activity_level: float,
    min_nodes: int,
    exclude_edges_below_threshold: bool = True,
    params: Params | None = None,
    rng: np.random.Generator | None = None,
    small_world: bool = True,
) -> dict:
    """Compute deterministic network metrics for one (recording, lag) adjacency matrix.

    Mirrors the active-node subsetting + metric calls in ``ExtractNetMet.m``
    (weighted adjM path). ``small_world=False`` skips small-worldness (and
    the normalised CC/PL it brings), the slowest part on a dense network and
    not a node metric — for callers that want the node metrics only.
    """
    adj_m = adj_m.copy()
    adj_m[adj_m < 0] = 0.0
    adj_m = np.nan_to_num(adj_m, nan=0.0)

    node_strength_full = adj_m.sum(axis=0)
    activity_level = spike_counts / duration_s
    inclusion_index = np.nonzero((node_strength_full != 0) & (activity_level >= min_activity_level))[0]
    a_n = len(inclusion_index)

    result: dict = {"aN": a_n, "activeChannelIndex": inclusion_index}

    if a_n < min_nodes:
        return result

    sub = adj_m[np.ix_(inclusion_index, inclusion_index)]
    result["adjMsub"] = sub  # not JSON-serialized — see _run_step4_network_metrics

    nd, mew = nm.find_node_deg_edge_weight(
        sub, exclude_zeros=exclude_edges_below_threshold,
    )
    result["ND"] = nd
    result["MEW"] = mew
    result["NS"] = nm.strengths_und(sub)
    result["Dens"] = nm.density_und(sub)

    # a_n >= min_nodes is already guaranteed by the early return above, so
    # unlike ExtractNetMet.m (which nan-guards this block with an explicit
    # "aN >= minNumberOfNodesToCalNetMet" check) it's unconditional here.
    result["NDmean"] = float(np.nanmean(nd))
    nd_p75 = np.percentile(nd, 75)
    result["NDtop25"] = float(np.mean(nd[nd >= nd_p75]))
    result["NSmean"] = float(np.nanmean(result["NS"]))

    # Mean of the significant (nonzero) edges — every matrix entry, not just
    # the upper triangle, matching ExtractNetMet.m's `adjM(abs(adjM) > 0)`.
    sig_edges = sub[np.abs(sub) > 0]
    if sig_edges.size:
        result["sigEdgesMean"] = float(np.mean(sig_edges))
        sig_edges_p90 = np.percentile(sig_edges, 90)
        result["sigEdgesTop10"] = float(np.mean(sig_edges[sig_edges >= sig_edges_p90]))

    # Raw (unnormalized) clustering coefficient / path length — independently
    # useful/testable deterministic quantities, but NOT what MATLAB saves as
    # NetMet.CC/NetMet.PL (see the small-worldness block below for those).
    result["CC_raw"] = nm.clustering_coef_wu(sub)
    result["CC_rawMean"] = float(np.mean(result["CC_raw"]))

    length_mat = nm.weight_conversion_lengths(sub)
    dist = nm.distance_wei(length_mat)
    pl_raw, _ = nm.charpath(dist)
    result["PL_raw"] = pl_raw

    result["Eglob"] = nm.efficiency_wei_global(sub)

    # ── Small-worldness (SW/SWw + the saved, null-model-normalized CC/PL) ──
    # MATLAB's own gate here is strictly "> minNumberOfNodesToCalNetMet"
    # (ExtractNetMet.m), unlike every other block's "aN >= ..." — faithfully
    # replicated, not a typo.
    if a_n > min_nodes and small_world:
        if rng is None:
            rng = np.random.default_rng()
        dist_profile = squareform(pdist(sub))
        lattice_net = latmio_und_v2(sub, 10000, dist_profile, rng=rng)
        random_net = randmio_und_v2(sub, 5000, rng=rng)
        sw, sww, cc, pl = nm.small_worldness_rl_wu(sub, random_net, lattice_net)
        result["SW"] = sw
        result["SWw"] = sww
        result["CC"] = cc
        result["PL"] = pl

    sub_nrm = nm.weight_conversion_normalize(sub)
    eloc = nm.efficiency_wei_local(sub_nrm)
    result["Eloc"] = eloc
    result["ElocMean"] = float(np.mean(eloc))

    path_len_net = 1.0 / (sub + 0.01)
    bc = nm.betweenness_wei(path_len_net)
    n = sub.shape[0]
    result["BC"] = bc / ((n - 1) * (n - 2)) if n > 2 else np.full(n, np.nan)

    with np.errstate(divide="ignore"):
        mean_dist = dist.mean(axis=0)
        result["NE"] = 1.0 / mean_dist

    # ── Modularity-dependent metrics (stochastic Ci — see modularity.py) ──
    if params is not None and a_n > 1:
        ci, q, _num_repeats = mod_consensus_cluster_iterate(sub, threshold=0.4, rep_num=50, rng=rng)
        result["Ci"] = ci
        result["Q"] = q
        result["nMod"] = int(ci.max())

        # PC = normalized participation coefficient — matches what MATLAB
        # actually saves as NetMet.PC (participation_coef_norm.m's 1st
        # output) and feeds into node cartography / hub classification /
        # the "4_MEA_NetworkPlotNodedegreeParticipationcoefficient.png"
        # plot. PC_raw is the deterministic (given Ci) 3rd output, kept
        # separately since it's independently testable/useful.
        pc_norm, pc_residual, pc_raw, _between_mod_k = nm.participation_coef_norm(sub, ci, n_iter=100, rng=rng)
        z = nm.module_degree_zscore(sub, ci)
        result["PC"] = pc_norm
        result["PC_raw"] = pc_raw
        result["PC_residual"] = pc_residual
        result["Z"] = z

        result["PCmean"] = float(np.mean(pc_norm))
        pc_p90 = np.percentile(pc_norm, 90)
        pc_p10 = np.percentile(pc_norm, 10)
        result["PCmeanTop10"] = float(np.mean(pc_norm[pc_norm >= pc_p90]))
        result["PCmeanBottom10"] = float(np.mean(pc_norm[pc_norm <= pc_p10]))
        result["percentZscoreGreaterThanZero"] = float(np.sum(z > 0) / len(z) * 100)
        result["percentZscoreLessThanZero"] = float(np.sum(z < 0) / len(z) * 100)

        result["RC"] = nm.rich_club_wu(sub)

        nd_cart_div, pop_num_nc = nm.classify_node_cartography(
            pc_norm, z,
            params.hub_boundary_wm_d_deg, params.peri_part_coef,
            params.non_hub_connector_part_coef, params.pro_hub_part_coef,
            params.connector_hub_part_coef,
        )
        result["NdCartDiv"] = nd_cart_div
        for i in range(6):
            result[f"NCpn{i + 1}"] = float(pop_num_nc[i] / a_n)
            result[f"NCpn{i + 1}count"] = int(pop_num_nc[i])

        hub3, hub4 = nm.hub_classification(result["ND"], pc_norm, result["BC"], result["NE"])
        result["Hub3"] = hub3
        result["Hub4"] = hub4

    # ── Controllability ────────────────────────────────────────────────────────
    ave_control = nm.average_controllability(adj_m)
    if len(ave_control) > 0:
        ave_control_sub = ave_control[inclusion_index]
        result["aveControl"] = ave_control_sub
        result["aveControlMean"] = float(np.mean(ave_control_sub))
        p75 = np.percentile(ave_control_sub, 75)
        result["aveControlTop25"] = float(np.mean(ave_control_sub[ave_control_sub >= p75]))

    modal_control = nm.modal_controllability(adj_m)
    if len(modal_control) > 0:
        modal_control_sub = modal_control[inclusion_index]
        result["modalControl"] = modal_control_sub
        result["modalControlMean"] = float(np.mean(modal_control_sub))
        result["modalControlPrctLessThanThreshold"] = float(np.mean(modal_control_sub < 0.975))

    return result


# NMF-related arrays that are NOT indexed by node/channel (rank-k sweeps,
# factor matrices) — must be excluded from the generic "any array => spread
# across NodeLevel.csv rows by channel index" logic below, since their
# length can coincidentally match the active-node count and get silently
# (and wrongly) treated as per-channel data.
_NMF_NON_NODE_KEYS = frozenset({
    "nnmf_residuals", "nnmf_var_explained", "randResidualPerComponent",
    "downSampleSpikeMatrix", "nmfFactors", "nmfWeights",
    "nmfFactorsVarThreshold", "nmfWeightsVarThreshold",
}) | PCA_NON_NODE_KEYS

# Edge-weight bounds for the "scaled to entire data batch" network plots.
# MATLAB hardcodes ``minMax.EW = [0.1, 1]`` (MEApipeline.m) rather than deriving
# it from the data, so the scaled variants share a fixed edge scale.
_EDGE_BATCH_BOUNDS = (0.1, 1.0)


def _batch_metric_bounds(all_results: dict, metric: str) -> tuple[float, float] | None:
    """Pool a node-level metric across every recording/lag and return its
    ``(min, max)``, or ``None`` if the metric is absent everywhere.

    Mirrors ``findMinMaxNetMetTable.m``, which reads the whole
    ``NetworkActivity_NodeLevel.csv`` column (all recordings and all lags
    pooled together) to get the shared bounds for the batch-scaled plots.
    """
    chunks = []
    for rec_results in all_results.values():
        for metrics in rec_results.values():
            arr = metrics.get(metric)
            if arr is None:
                continue
            a = np.asarray(arr, dtype=float).ravel()
            a = a[np.isfinite(a)]
            if a.size:
                chunks.append(a)
    if not chunks:
        return None
    pooled = np.concatenate(chunks)
    return float(pooled.min()), float(pooled.max())


#: The spatial network plots: ``(filename, colour metric, colour legend name,
#: size metric, size legend name)``. At module level because the bundle renderer
#: has to be able to *name* a variant without re-deriving the rule — see
#: :func:`variant_stem`. The batch maximum each scaled variant needs is just
#: ``batch_bounds[size metric][1]`` and is looked up where it is used.
#:
#: Controllability plots are only produced when those (optional) metrics are
#: present; the drawing loop's ``color_key not in metrics`` guard skips them.
#: No batch bound is pooled for those two, so their scaled variant shares only
#: the node-size and edge scale, not the colour scale.
#: The size-legend names follow MATLAB: lower case on the base plot
#: (``StandardisedNetworkPlot.m``), capitalised on the colour-mapped ones
#: (``StandardisedNetworkPlotNodeColourMap.m``).
SPATIAL_PLOTS = (
    ("2_MEA_NetworkPlot.png", None, "None", "ND", "node degree"),
    ("3_MEA_NetworkPlotNodedegreeBetweennesscentrality.png", "BC",
     "Betweenness centrality", "ND", "Node degree"),
    ("4_MEA_NetworkPlotNodedegreeParticipationcoefficient.png", "PC",
     "Participation coefficient", "ND", "Node degree"),
    ("5_MEA_NetworkPlotNodestrengthLocalefficiency.png", "Eloc",
     "Local efficiency", "NS", "Node strength"),
    ("10_MEA_NetworkPlotNodedegreeAveragecontrollability.png", "aveControl",
     "Average controllability", "ND", "Node degree"),
    ("11_MEA_NetworkPlotNodedegreeModalcontrollability.png", "modalControl",
     "Modal controllability", "ND", "Node degree"),
)

#: How each spatial network plot is drawn: to this recording's own range, to the
#: batch's, or the two side by side.
FIGURE_VARIANTS = ("plain", "scaled", "combined")


def variant_stem(base: str, variant: str) -> str | None:
    """The filename stem *variant* of the plot *base* is written under.

    ``None`` when there is no such variant: only the spatial network plots come
    in scaled and combined versions, and ``plain`` is the base itself.
    """
    if variant == "plain":
        return Path(base).stem
    spec = next((s for s in SPATIAL_PLOTS if Path(s[0]).stem == Path(base).stem),
                None)
    if spec is None:
        return None
    fname, color_key, color_name = spec[0], spec[1], spec[2]
    if variant == "scaled":
        return Path(fname.replace("_MEA_NetworkPlot", "_scaled_MEA_NetworkPlot",
                                  1)).stem
    if variant == "combined":
        # MATLAB names this "<n>_combined_MEA_NetworkPlot" plus the colour
        # legend name, rather than the concatenated size+colour suffix the
        # single plots use.
        stem = f"{fname.split('_', 1)[0]}_combined_MEA_NetworkPlot"
        return stem + (f"_{color_name}" if color_key is not None else "")
    return None


def _graph_metric_names(channels_arr, metrics) -> list | None:
    """The active channels' names, for reading a figure; ``None`` if unknown."""
    try:
        return np.asarray(channels_arr)[metrics["activeChannelIndex"]].tolist()
    except Exception:
        return None


def spatial_node_noun(params: Params, coords_all) -> str | None:
    """What a spatial plot calls its nodes, when the positions alone would mislead.

    Stored positions used to be read as cells, which is right for CAT-NAP. A
    sorted run's nodes are units, and a detected MaxWell run (which stores its
    electrode positions too) has electrodes. ``None`` leaves the plot's own
    rule in place.
    """
    if coords_all is None or getattr(params, "suite2p_mode", False):
        return None
    return "electrode" if getattr(params, "spike_source", "detect") == "detect" else "unit"


def recording_positions(params: Params, adj_data=None, spike_data=None
                        ) -> tuple[np.ndarray | None, np.ndarray | None]:
    """``(node_coords, electrode_coords)`` for one recording's spatial plots.

    Read from the adjacency file (step 3 stores both when the spike file has
    them). A run whose step 3 predates that — a detected MaxWell run made
    before node positions were stored — falls back to the spike file, so its
    spatial plots can still be drawn.
    """
    from meanap.pipeline.channel_layout import file_node_coords

    files = getattr(adj_data, "files", ())
    nodes = np.asarray(adj_data["coords"], dtype=float) if "coords" in files else None
    electrodes = (np.asarray(adj_data["electrode_coords"], dtype=float)
                  if "electrode_coords" in files else None)
    spike_files = getattr(spike_data, "files", ())
    if nodes is None and spike_data is not None:
        channels = adj_data["channels"] if "channels" in files else None
        nodes = file_node_coords(spike_data, channels)
    if electrodes is None and "electrode_coords" in spike_files:
        electrodes = np.asarray(spike_data["electrode_coords"], dtype=float)
    return nodes, electrodes


def _plot_recording_lag(
    rec: RecordingInfo,
    lag_ms,
    metrics: dict,
    channels_arr: np.ndarray,
    params: Params,
    out_dir: Path,
    log: Callable[[str], None],
    batch_bounds: dict[str, tuple[float, float] | None],
    coords_all: np.ndarray | None = None,
    cell_types: tuple[np.ndarray, list[str]] | None = None,
    sub_dir: str | None = None,
    background: tuple | None = None,
    node_size_scale: float | str = "fit",
    fmt: str = "png",
    only: str | None = None,
    style: "NetworkStyle | None" = None,
    st_diag: dict | None = None,
    electrode_coords: np.ndarray | None = None,
) -> list[Path]:
    """Draw every step-4A plot for one recording/lag.

    Produces both the individual-scaled plots (each colored/sized to this
    recording's own range) and, for the spatial network plots, ``_scaled``
    variants whose node-size / node-color / edge scales come from
    ``batch_bounds`` (the whole batch's pooled range) so they can be compared
    across recordings — matching MATLAB's ``useMinMaxBoundsForPlots`` pass in
    ``PlotIndvNetMet.m``.

    ``coords_all`` supplies node positions directly (one row per channel in
    ``channels_arr``) instead of looking them up in the MEA channel layout —
    the CAT-NAP path passes suite2p cell centroids, so the whole figure set is
    shared between electrophysiology and calcium imaging rather than
    duplicated.

    ``cell_types`` is an ``(n_channels, n_markers)`` membership matrix and its
    marker names, aligned with ``channels_arr``. When given, every spatial
    network plot draws each node's full genetic identity as concentric marker
    rings — CAT-NAP's use for the immunohistochemistry panel.

    ``sub_dir`` nests the output under the recording's lag folder, so the same
    figure set can be drawn more than once per lag — CAT-NAP uses it to redraw
    everything per cell-type subnetwork alongside the whole-network version.

    ``background`` is an ``(image, extent)`` pair — CAT-NAP passes suite2p's
    mean projection — used for **one** extra side-by-side figure showing the
    field of view next to the network. It is deliberately not drawn under the
    ordinary spatial plots: with a few hundred nodes and a dense edge set the
    image is completely covered, so it adds clutter without adding information.
    ``node_size_scale`` is forwarded to ``plot_network``; ``"auto"`` sizes nodes
    from how densely they are packed, which calcium imaging fields need and MEA
    layouts are unaffected by.
    ``fmt`` is the image format — the suffix drives matplotlib, so ``"svg"`` (or
    ``"pdf"``) yields editable vector output for figures headed to a paper.
    ``only`` restricts the call to the single figure with that base name, which
    is how the viewer renders one plot per request instead of the whole set.
    ``st_diag`` feeds the SA/TA diagnostic (``13_SpatialTemporalAutocorrelation``),
    drawn only when the network has SA/TA metrics: ``raw`` (unthresholded
    matrices keyed like the adjacency file, ``adjM<lag>mslag``), ``dist``
    (between all channels), ``rate`` (per channel), and the axis labels
    ``dist_unit`` and ``rate_label``. Everything is per channel and indexed
    through ``activeChannelIndex`` here.
    Returns the paths actually written.
    """
    # What every figure here calls a node: an electrode, a sorted unit, or a cell.
    _node_noun = (spatial_node_noun(params, coords_all)
                  or ("electrode" if coords_all is None else "cell"))
    if "adjMsub" not in metrics:
        return []

    rec_out_dir = out_dir / "4A_IndividualNetworkAnalysis" / rec.group / rec.filename
    # "1000mslag" for STTC, "1000msbin" for a CAT-NAP correlation run — the
    # number means a different thing in each, so the folder says which.
    lag_dir = rec_out_dir / timescale_folder(lag_ms, params)
    if sub_dir:
        lag_dir = lag_dir.joinpath(*str(sub_dir).split("/"))

    written: list[Path] = []

    def want(name: str) -> Path | None:
        """Path for one figure, or ``None`` when this render skips it.

        Centralising the naming here is what lets the same call sites serve
        both the pipeline (every figure, PNG) and the viewer (one figure, any
        format) without a second copy of the figure list.
        """
        stem = Path(name).stem
        if only is not None and stem != only:
            return None
        path = lag_dir / f"{stem}.{fmt}"
        written.append(path)
        return path

    if (p := want(f"1_adjM{lag_ms}msConnectivityStats.png")) is not None:
        # Names for an interactive view only; the figure is the same without.
        try:
            node_names = np.asarray(channels_arr)[metrics["activeChannelIndex"]].tolist()
        except Exception:
            node_names = None
        plot_connectivity_stats(
            metrics["adjMsub"], metrics["ND"], metrics["NS"], lag_ms,
            rec.filename, p,
            exclude_edges_below_threshold=params.exclude_edges_below_threshold,
            node_names=node_names,
            node_noun=_node_noun,
        )

    try:
        channels_active = channels_arr[metrics["activeChannelIndex"]]
        coords_active = (None if coords_all is None
                         else np.asarray(coords_all)[metrics["activeChannelIndex"]])
        spatial_extra = dict(node_noun=_node_noun,
                             electrode_coords=electrode_coords)
        ct_active = None
        if cell_types is not None:
            ct_matrix, ct_names = cell_types
            ct_active = (np.asarray(ct_matrix)[metrics["activeChannelIndex"]], ct_names)
        for fname, color_key, color_name, size_key, size_name in SPATIAL_PLOTS:
            if size_key not in metrics:
                continue
            # The batch maximum for the size metric is the whole of what the
            # scaled variant needs from the pooled bounds.
            size_max = (batch_bounds[size_key][1]
                        if batch_bounds.get(size_key) else None)
            if color_key is not None and color_key not in metrics:
                continue
            z = metrics[size_key]
            z2 = metrics[color_key] if color_key is not None else None

            # Individual-scaled (this recording's own range).
            if (p := want(fname)) is not None:
                plot_spatial_network(
                    metrics["adjMsub"], channels_active, layout_of(params),
                    z, z2, color_name, lag_ms, rec.filename,
                    p, z_name=size_name,
                    coords_override=coords_active, cell_types=ct_active,
                    node_size_scale=node_size_scale, style=style, **spatial_extra,
                )

            # Batch-scaled variant + side-by-side combined figure, if we have a
            # batch max for the size metric.
            if size_max is not None:
                color_bounds = batch_bounds.get(color_key) if color_key is not None else None
                scaled_name = fname.replace("_MEA_NetworkPlot", "_scaled_MEA_NetworkPlot", 1)
                if (p := want(scaled_name)) is not None:
                    plot_spatial_network(
                        metrics["adjMsub"], channels_active, layout_of(params),
                        z, z2, color_name, lag_ms, rec.filename,
                        p, z_name=size_name,
                        z_scale_override=size_max,
                        z2_bounds_override=color_bounds,
                        edge_bounds_override=_EDGE_BATCH_BOUNDS,
                        coords_override=coords_active, cell_types=ct_active,
                        node_size_scale=node_size_scale, style=style, **spatial_extra,
                    )
                # MATLAB names the combined figure "<n>_combined_MEA_NetworkPlot"
                # plus "_<color legend name>" when there's a colour metric (e.g.
                # "10_combined_MEA_NetworkPlot_Average controllability"), rather
                # than the concatenated size+colour suffix of the single plots.
                num_prefix = fname.split("_", 1)[0]
                combined_name = f"{num_prefix}_combined_MEA_NetworkPlot"
                if color_key is not None:
                    combined_name += f"_{color_name}"
                combined_name += ".png"
                if (p := want(combined_name)) is not None:
                    plot_spatial_network_combined(
                        metrics["adjMsub"], channels_active, layout_of(params),
                        z, z2, color_name, lag_ms, rec.filename,
                        p, z_name=size_name,
                        z_scale_override=size_max,
                        z2_bounds_override=color_bounds,
                        edge_bounds_override=_EDGE_BATCH_BOUNDS,
                        coords_override=coords_active, cell_types=ct_active,
                        node_size_scale=node_size_scale, style=style, **spatial_extra,
                    )
    except ValueError as e:
        log(f"  [{rec.filename}] skipped spatial network plot: {e}")

    if background is not None:
        try:
            if (p := want("12_MeanImageAndNetwork.png")) is not None:
                plot_network_beside_field(
                    metrics["adjMsub"], channels_active, layout_of(params),
                    metrics["ND"], lag_ms, rec.filename, p,
                    background=background,
                    coords_override=coords_active,
                    node_size_scale=node_size_scale,
                )
        except Exception as e:
            log(f"  [{rec.filename}] skipped field-of-view figure: {e}")

    if "PC" in metrics:
        if (p := want(f"9_adjM{lag_ms}msNodeCartography.png")) is not None:
            plot_node_cartography(
                metrics["PC"], metrics["Z"], params, lag_ms, rec.filename, p,
                boundaries=metrics.get("cartographyBoundaries"),
                nd_cart_div=metrics.get("NdCartDiv"),
                names=_graph_metric_names(channels_arr, metrics),
                noun=_node_noun,
            )

    if "NdCartDiv" in metrics:
        if (p := want("9_circular_NetworkPlotNodeCartography.png")) is not None:
            plot_circular_cartography_network(
                metrics["adjMsub"], metrics["NdCartDiv"],
                lag_ms, rec.filename, p,
                edge_thresh=params.exclude_edges_below_threshold * 0.0001,
                names=_graph_metric_names(channels_arr, metrics),
                noun=_node_noun, style=style,
            )

    if "Ci" in metrics:
        if (p := want("6_circular_NetworkPlotNodedegreeModule.png")) is not None:
            plot_circular_module_network(
                metrics["adjMsub"], metrics["Ci"], metrics["ND"],
                lag_ms, rec.filename, p,
                names=_graph_metric_names(channels_arr, metrics),
                noun=_node_noun, style=style,
            )

    try:
        if (p := want(f"7_adjM{lag_ms}msGraphMetricsByNode.png")) is not None:
            plot_graph_metrics_by_node(
                nd=metrics["ND"],
                mew=metrics["MEW"],
                ns=metrics["NS"],
                z=metrics.get("Z"),
                eloc=metrics.get("Eloc"),
                pc=metrics.get("PC"),
                bc=metrics.get("BC"),
                lag_ms=lag_ms,
                recording_name=rec.filename,
                out_path=p,
                names=_graph_metric_names(channels_arr, metrics),
                noun=_node_noun,
                # The half-violin jitter is the only randomness in the 4A set.
                # Left unseeded it made this one figure differ between two
                # otherwise-identical seeded runs — and between the pipeline's
                # copy and a viewer's. Derived per recording+lag like every
                # other stochastic stage (see pipeline/rng.py).
                rng=make_rng(params.random_seed, "step4-plots", rec.filename, lag_ms),
            )
    except Exception as e:
        log(f"  [{rec.filename}] skipped graph-metrics-by-node plot: {e}")

    raw = (st_diag or {}).get("raw", {}).get(f"adjM{lag_ms}mslag")
    if raw is not None and "SA_lambda" in metrics:
        try:
            if (p := want("13_SpatialTemporalAutocorrelation.png")) is not None:
                idx = np.asarray(metrics["activeChannelIndex"], dtype=int)
                if coords_all is not None:
                    xy = np.asarray(coords_all, dtype=float)[idx]
                else:
                    layout_ch, layout_xy = get_coords_from_layout(layout_of(params))
                    by_id = dict(zip(layout_ch.tolist(), map(tuple, layout_xy)))
                    xy = np.array([by_id.get(int(c), (np.nan, np.nan))
                                   for c in np.asarray(channels_arr)[idx]], dtype=float)
                plot_spatiotemporal_diagnostic(
                    np.asarray(raw, dtype=float)[np.ix_(idx, idx)],
                    np.asarray(st_diag["dist"], dtype=float)[np.ix_(idx, idx)],
                    xy, metrics, np.asarray(st_diag["rate"], dtype=float)[idx], p,
                    title=f"{rec.filename} — {timescale_folder_display(lag_ms, params)}",
                    dist_unit=st_diag.get("dist_unit", "electrode pitches"),
                    rate_label=st_diag.get("rate_label", "Firing rate (Hz)"),
                )
        except Exception as e:
            log(f"  [{rec.filename}] skipped spatial/temporal autocorrelation plot: {e}")

    # ``want`` records intent; a plot guarded by a try/except may not have
    # produced its file, so report what is actually on disk.
    return [p for p in written if p.exists()]


# Peak per-worker RAM for Step 4: NMF's downsampled spike matrix + sklearn NMF
# working set + (in the plot phase) a matplotlib figure or two. All modest;
# ~0.6 GB is a safe cap so a 16 GB box still gets several workers.
_STEP4_MEM_PER_TASK_GB = 0.6


def _describe_network(metrics: dict, min_nodes: int) -> str:
    """The shape of the network one lag produced, in one line.

    Node count first: a recording that fell below ``min_nodes`` has no metrics
    at all, and saying so here is the difference between a Verbose log that
    explains an empty row in the CSV and one that does not.
    """
    active = int(metrics.get("aN", 0))
    if active < min_nodes:
        return (f"{active} active nodes — below the {min_nodes}-node floor, "
                f"no metrics computed")

    parts = [f"{active} active nodes"]
    density = metrics.get("Dens")
    if density is not None:
        parts.append(f"density {float(density):.3f}")
    q = metrics.get("Q")
    n_mod = metrics.get("nMod")
    if q is not None and n_mod is not None:
        parts.append(f"{int(n_mod)} modules (Q {float(q):.3f})")
    sw = metrics.get("SW")
    if sw is not None and np.isfinite(sw):
        parts.append(f"small-worldness {float(sw):.2f}")
    eglob = metrics.get("Eglob")
    if eglob is not None:
        parts.append(f"global efficiency {float(eglob):.3f}")
    return ", ".join(parts)


def _spatiotemporal_inputs(
    params: Params, adj_data, spike_data, channels_arr: np.ndarray,
    spike_times_list: list[np.ndarray], duration_s: float, filename: str,
    logs: list[str],
) -> dict | None:
    """What the SA/TA metrics need beyond each lag's own matrices, or ``None``.

    Computed once per recording: node distances (in electrode pitches — see
    :func:`node_distances_in_pitches`) and each channel's TA-Δ₁, read off its
    spike counts in ``Params.ta_bin_ms`` bins. Returns ``None``, having said
    why, when the layout has no coordinates or the adjacency file predates the
    unthresholded matrices being saved beside the thresholded ones.
    """
    if not any(k.endswith("_raw") for k in adj_data.files):
        logs.append(f"  [{filename}] skipping spatial/temporal autocorrelation: "
                    "the adjacency file has no unthresholded matrices (re-run step 3)")
        return None
    try:
        node_coords = adj_data["coords"] if "coords" in adj_data.files else None
        dist = node_distances_in_pitches(
            layout_of(params), channels_arr, spike_data, node_coords=node_coords)
    except ValueError as e:
        logs.append(f"  [{filename}] skipping spatial/temporal autocorrelation: {e}")
        return None
    bin_s = params.ta_bin_ms / 1000.0
    counts = bin_event_times(spike_times_list, duration_s, bin_s)
    return {"dist": dist, "ta": temporal_autocorrelation(counts),
            "n_timepoints": counts.shape[1], "bin_s": bin_s}


def _load_recording_spikes(
    params: Params, rec: RecordingInfo, spike_path: Path,
) -> tuple | None:
    """One recording's spike trains as step 4 analyses them.

    The active spike method, grounded electrodes silenced, truncated to the
    analysed span. Returns ``(spike_data, fs, channels, duration_s,
    spike_times_list)``, or ``None`` when the duration is in neither the spike
    file nor a readable raw recording. Shared by the compute phase and the plot
    phase, which needs firing rates for the SA/TA diagnostic.
    """
    spike_data = np.load(spike_path)
    fs = float(spike_data["fs"][0])
    channels_arr = spike_data["channels"]
    n_channels = len(channels_arr)
    duration_s, _ = resolve_duration_s(
        spike_data, find_raw_file(params.raw_data, rec.filename), fs, n_channels,
    )
    if duration_s is None:
        return None
    method = active_spike_method(params)
    spike_times_full = load_spike_times_npz(spike_path)
    require_spike_method(spike_times_full, method, rec.filename)
    spike_times_dict = {
        ch: spike_times_full.get(ch, {}).get(method, np.array([]))
        for ch in range(n_channels)
    }
    ground_electrodes = parse_ground_electrodes(rec.ground)
    if ground_electrodes:
        spike_times_dict = ground_spike_times_dict(spike_times_dict, channels_arr, ground_electrodes)
    spike_times_dict, duration_s = truncate_spike_times(spike_times_dict, duration_s, params)
    return (spike_data, fs, channels_arr, duration_s,
            [spike_times_dict[ch] for ch in range(n_channels)])


def _step4_compute_one(
    task: tuple[Params, RecordingInfo, str],
) -> tuple[str, dict | None, np.ndarray | None, list[str]]:
    """Phase A worker: compute one recording's network metrics (effRank, NMF,
    per-lag metrics). Module-level/picklable for ``spawn``. Returns the metrics
    keyed by lag (or ``None`` if skipped), the channel array (needed by the
    plot phase), and the log lines it produced.

    The two dimensionality metrics are the expensive ones here — together most
    of what this costs — and ``Params.compute_nmf`` / ``compute_eff_rank``
    switch them off, leaving their fields out of the results the way
    ``ExtractNetMet.m`` does for a metric absent from ``netMetToCal``."""
    params, rec, output_root_str = task
    output_root = Path(output_root_str)
    locator = build_input_locator(params, output_root)

    lag_values = params.func_con_lag_val
    min_nodes = params.min_number_of_nodes_to_cal_net_met
    logs: list[str] = []
    # Level-aware view of the same buffer: the parent replays these lines, but
    # only this process ever sees the numbers behind them.
    vlog = as_run_log(logs.append, params.verbose_level)

    adj_path = locator.adjm_file(rec.filename)
    spike_path = locator.spike_file(rec.filename)
    if adj_path is None:
        logs.append(f"  [{rec.filename}] SKIP: adjacency matrices not found "
                    f"({rec.filename}_adjM.npz)")
        return rec.filename, None, None, logs
    if spike_path is None:
        logs.append(f"  [{rec.filename}] SKIP: spike data not found ({rec.filename}_spikes.npz)")
        return rec.filename, None, None, logs

    # Derived from the recording name, not from a shared stream, so the
    # stochastic metrics (Ci/Q/PC-norm/SW/NMF) don't depend on how many
    # workers the pool used or what order recordings completed in.
    rng = make_rng(params.random_seed, "step4", rec.filename)
    # NMF draws from its own stream, on the same principle as "step4-plots"
    # below: a metric you switch off must not move the metrics you kept, and
    # sharing one generator would make Ci/Q/PC/SW depend on whether NMF ran.
    dimensionality_rng = make_rng(
        params.random_seed, "step4-dimensionality", rec.filename)

    logs.append(f"  [{rec.filename}] loading adjacency matrices...")
    vlog.debug(f"      reading {adj_path}")
    adj_data = np.load(adj_path)
    loaded = _load_recording_spikes(params, rec, spike_path)
    if loaded is None:
        logs.append(f"  [{rec.filename}] SKIP: recording duration unavailable "
                    f"(not in the spike file, and the raw recording could not be read)")
        return rec.filename, None, None, logs
    spike_data, fs, channels_arr, duration_s, spike_times_list = loaded
    n_channels = len(channels_arr)
    spike_counts = np.array([len(t) for t in spike_times_list])
    vlog.debug(f"      [{rec.filename}] {n_channels} channels, {duration_s:.1f}s, "
               f"{int(spike_counts.sum())} spikes; node floor {min_nodes}, "
               f"activity floor {params.min_activity_level} Hz; "
               f"effective rank {'on' if params.compute_eff_rank else 'off'}, "
               f"NMF {'on' if params.compute_nmf else 'off'}, "
               f"PCA {'on' if params.compute_pca else 'off'}")

    # ``None`` means "not asked for" and leaves the field out entirely, as
    # ExtractNetMet.m does for a metric missing from netMetToCal — distinct
    # from the NaN a failed computation writes, which says it was tried.
    eff_rank = None
    if params.compute_eff_rank:
        try:
            eff_rank = nm.effective_rank(
                spike_times_list, fs, duration_s,
                params.eff_rank_downsample_freq, params.eff_rank_cal_method
            )
        except Exception as e:
            logs.append(f"  [{rec.filename}] WARNING: could not compute effective rank: {e}")
            eff_rank = float('nan')
    else:
        logs.append(f"  [{rec.filename}] skipping effective rank (switched off)")

    nmf_result = {}
    if params.compute_nmf:
        try:
            logs.append(f"  [{rec.filename}] computing NMF components...")
            nmf_result = cal_nmf(
                spike_times_list, spike_counts, duration_s,
                params.nmf_downsample_freq, fs,
                include_nmf_components=params.include_nmf_components,
                rng=dimensionality_rng,
                plateau_gain=params.nmf_plateau_gain,
            )
        except Exception as e:
            logs.append(f"  [{rec.filename}] WARNING: could not compute NMF components: {e}")
            nmf_result = {}
    else:
        logs.append(f"  [{rec.filename}] skipping NMF components (switched off)")

    pca_result = {}
    if params.compute_pca:
        try:
            pca_result = cal_pca(
                spike_times_list, spike_counts, duration_s,
                params.nmf_downsample_freq, fs, method=params.pca_method,
                # Its own stream, like NMF's: switching PCA on or off must
                # not move NMF's fits or the network metrics.
                rng=make_rng(params.random_seed, "step4-pca", rec.filename),
            )
        except Exception as e:
            logs.append(f"  [{rec.filename}] WARNING: could not compute PCA components: {e}")

    st_inputs = None
    if params.compute_spatiotemporal:
        st_inputs = _spatiotemporal_inputs(
            params, adj_data, spike_data, channels_arr, spike_times_list,
            duration_s, rec.filename, logs)
    # Its own stream, for the reason the dimensionality one has its own: the
    # model's draws must not move Ci/Q/PC/SW when it is switched on.
    st_rng = make_rng(params.random_seed, "step4-spatiotemporal", rec.filename)

    rec_results: dict = {}
    for lag_ms in lag_values:
        key = f"adjM{lag_ms}mslag"
        if key not in adj_data:
            continue
        logs.append(f"  [{rec.filename}] computing network metrics (lag={lag_ms}ms)...")
        lag_started = time.perf_counter()
        metrics = compute_network_metrics(
            adj_data[key], spike_counts, duration_s,
            params.min_activity_level, min_nodes,
            exclude_edges_below_threshold=params.exclude_edges_below_threshold,
            params=params, rng=rng,
        )
        vlog.detail(f"      lag {lag_ms}ms: {_describe_network(metrics, min_nodes)} "
                    f"in {format_elapsed(time.perf_counter() - lag_started)}")
        if eff_rank is not None:
            metrics["effRank"] = eff_rank
        metrics.update(nmf_result)
        metrics.update(pca_result)
        raw_key = f"{key}_raw"
        if st_inputs is not None and raw_key in adj_data:
            try:
                metrics.update(spatiotemporal_metrics(
                    metrics, adj_data[raw_key], st_inputs["dist"], st_inputs["ta"],
                    n_timepoints=st_inputs["n_timepoints"],
                    sample_interval_s=st_inputs["bin_s"],
                    null_model=params.spatiotemporal_null_model,
                    n_reps=params.spatiotemporal_null_reps,
                    exclude_zeros=params.exclude_edges_below_threshold,
                    rng=st_rng,
                ))
            except Exception as e:
                logs.append(f"  [{rec.filename}] WARNING: could not compute spatial/"
                            f"temporal autocorrelation (lag={lag_ms}ms): {e}")
        rec_results[f"{lag_ms}mslag"] = metrics

    return rec.filename, rec_results, channels_arr, logs


#: The two components figures, written once per recording beside its lag
#: folders (where MATLAB's ``plotNMF.m`` puts ``nNMF``): neither depends on
#: the lag.
PCA_FIGURE = "PCA_components"
NMF_FIGURE = "nNMF"


def plot_component_figures(
    rec: RecordingInfo,
    metrics: dict,
    activity: np.ndarray,
    bin_s: float,
    active: np.ndarray,
    params: Params,
    out_dir: Path,
    log,
    *,
    coords: np.ndarray | None = None,
    noun: str = "electrode",
    activity_label: str = "Spikes per bin",
    fmt: str = "png",
    only: str | None = None,
) -> list[Path]:
    """Draw ``PCA_components`` and ``nNMF`` for one recording; returns the paths written.

    ``activity`` is the ``(n_bins, n_units)`` matrix both methods were fitted
    to, ``active`` the units they used, ``coords`` every unit's position (or
    ``None`` to draw loadings as bars). ``metrics`` is any lag's: each figure
    is drawn only when its method's metrics are there. Shared by the
    electrophysiology and CAT-NAP pipelines. ``only`` names a single figure.
    """
    from meanap.pipeline.plotting_components import (
        nmf_component_set, pca_component_set, plot_activity_components,
    )
    from meanap.pipeline.rng import derive_seed_int

    rec_out_dir = out_dir / "4A_IndividualNetworkAnalysis" / rec.group / rec.filename
    active = np.asarray(active, dtype=bool)
    written: list[Path] = []

    def draw(stem: str, build) -> None:
        if only is not None and only != stem:
            return
        try:
            comp = build()
            path = rec_out_dir / f"{stem}.{fmt}"
            if comp is not None and plot_activity_components(
                    activity, bin_s, comp, path, coords=coords,
                    title=f"{rec.filename} — {comp.method} components",
                    noun=noun, activity_label=activity_label):
                written.append(path)
        except Exception as e:
            log(f"  [{rec.filename}] skipped {stem} figure: {e}")

    if "num_pca_components" in metrics:
        # Inactive units are fitted as NaN columns would be: left out, and
        # drawn grey on the map.
        masked = np.where(active[None, :], activity, 0.0)
        draw(PCA_FIGURE, lambda: pca_component_set(masked, metrics, params.pca_method))
    if "num_nnmf_components" in metrics:
        seed = derive_seed_int(params.random_seed, "step4-plots-nmf", rec.filename)
        draw(NMF_FIGURE, lambda: nmf_component_set(activity, active, metrics, seed))
    return written


def _channel_coords(params: Params, channels_arr: np.ndarray,
                    coords_all: np.ndarray | None) -> np.ndarray | None:
    """Every channel's drawing position, in ``channels_arr`` order, or ``None``.

    The stored positions when the run has them (sorted, MaxWell); otherwise
    looked up in the channel layout by electrode ID, NaN where the layout has
    no such electrode.
    """
    if coords_all is not None:
        return np.asarray(coords_all, dtype=float)
    try:
        layout_ch, layout_xy = get_coords_from_layout(layout_of(params))
    except ValueError:
        return None
    by_id = dict(zip(layout_ch.tolist(), map(tuple, layout_xy)))
    return np.array([by_id.get(int(c), (np.nan, np.nan))
                     for c in np.asarray(channels_arr).ravel()], dtype=float)


def _unit_ids_for(params: Params, output_root: Path, filename: str) -> np.ndarray | None:
    """The unit IDs of a sorted spike file, or None for a detected one."""
    spike_path = build_input_locator(params, output_root).spike_file(filename)
    if spike_path is None:
        return None
    with np.load(spike_path) as data:
        return data["unit_id"].astype(str) if "unit_id" in data.files else None


def _step4_plot_one(
    task: tuple[Params, RecordingInfo, dict, np.ndarray, str, dict],
) -> tuple[str, list[str]]:
    """Phase C worker: draw one recording's plots (individual- and
    batch-scaled) now that ``batch_bounds`` are known. Module-level/picklable
    for ``spawn``; writes its own PNGs and returns its log lines."""
    params, rec, rec_results, channels_arr, output_root_str, batch_bounds = task
    out_dir = Path(output_root_str) / "4_NetworkActivity"
    logs: list[str] = []

    def _log(msg: str) -> None:
        logs.append(msg)

    # Every 4A figure is a function of `metrics` + the stored adjacency, both of
    # which the bundle carries, so express mode skips them and the viewer
    # redraws on demand.
    if params.express_mode:
        return rec.filename, logs

    # Sorted and MaxWell runs store node positions with the adjacency (step 3
    # copies them from the spike file); other detected runs draw from the
    # channel layout.
    coords_all = None
    electrode_coords = None
    raw: dict[str, np.ndarray] = {}
    locator = build_input_locator(params, Path(output_root_str))
    adj_path = locator.adjm_file(rec.filename)
    if adj_path is not None:
        with np.load(adj_path) as adj_data:
            coords_all, electrode_coords = recording_positions(params, adj_data)
            if electrode_coords is None and (coords_all is not None
                                             or layout_of(params) == FROM_FILE_LAYOUT):
                # Step 3 ran before it stored the file's positions: a MaxWell
                # or sorted run, whose spike file still has them.
                spike_path = locator.spike_file(rec.filename)
                if spike_path is not None:
                    with np.load(spike_path, allow_pickle=True) as spike_data:
                        coords_all, electrode_coords = recording_positions(
                            params, adj_data, spike_data)
            raw = {k[: -len("_raw")]: adj_data[k] for k in adj_data.files if k.endswith("_raw")}

    first = next(iter(rec_results.values()), {})
    wants_components = "num_pca_components" in first or "num_nnmf_components" in first
    loaded = None
    if (params.compute_spatiotemporal and raw) or wants_components:
        try:
            spike_path = locator.spike_file(rec.filename)
            loaded = _load_recording_spikes(params, rec, spike_path) if spike_path else None
        except Exception as e:
            _log(f"  [{rec.filename}] could not reload spikes for plotting: {e}")

    if wants_components and loaded is not None:
        _, fs, _, duration_s, spike_times_list = loaded
        activity = binned_spike_counts(
            spike_times_list, duration_s, params.nmf_downsample_freq, fs)
        plot_component_figures(
            rec, first, activity, duration_s / activity.shape[0],
            np.array([len(t) for t in spike_times_list]) > 1,
            params, out_dir, _log,
            coords=_channel_coords(params, channels_arr, coords_all),
            noun=spatial_node_noun(params, coords_all) or "electrode",
        )

    st_diag = None
    if params.compute_spatiotemporal and raw:
        try:
            if loaded is not None:
                spike_data, _, _, duration_s, spike_times_list = loaded
                st_diag = {
                    "raw": raw,
                    "dist": node_distances_in_pitches(
                        layout_of(params), channels_arr, spike_data, node_coords=coords_all),
                    "rate": np.array([len(t) for t in spike_times_list]) / duration_s,
                    "dist_unit": "electrode pitches",
                    "rate_label": "Firing rate (Hz)",
                }
        except Exception as e:
            _log(f"  [{rec.filename}] skipped spatial/temporal autocorrelation plot: {e}")

    for lag_key, metrics in rec_results.items():
        lag_ms = int(lag_key.replace("mslag", ""))
        _log(f"  [{rec.filename}] plotting network metrics (lag={lag_ms}ms)...")
        _plot_recording_lag(
            rec, lag_ms, metrics, channels_arr, params, out_dir, _log, batch_bounds,
            coords_all=coords_all, st_diag=st_diag, electrode_coords=electrode_coords,
        )
    return rec.filename, logs


def cartography_landscapes(params: Params, all_results: dict[str, dict]) -> list[tuple]:
    """The pooled PC/Z landscapes the cartography boundaries are placed on.

    One ``(source_lag, target_lags, pc, z, bounds)`` per boundary set: with
    ``auto_set_cartography_boundaries_per_lag`` each lag pools its own nodes;
    otherwise one set, from ``cartography_lag_val[0]``, serves every lag.
    ``bounds`` is what :func:`nm.trial_landscape_density` places, or ``None``
    when there are too few values. Shared with the viewer, which redraws the
    landscape from a run's stored metrics.
    """
    lag_keys = sorted(
        {lag for rec in all_results.values() for lag in rec},
        key=lambda k: int(k.replace("mslag", "")),
    )
    if not lag_keys:
        return []

    if params.auto_set_cartography_boundaries_per_lag:
        # each lag: derive from its own pooled PC/Z, apply to itself
        plans = [(lk, [lk]) for lk in lag_keys]
    else:
        ref = f"{params.cartography_lag_val[0]}mslag"
        source = ref if ref in lag_keys else lag_keys[0]
        plans = [(source, lag_keys)]  # one boundary set → all lags

    out = []
    for source_lag, target_lags in plans:
        pc_pool, z_pool = [], []
        for rec in all_results.values():
            m = rec.get(source_lag)
            if m and "PC" in m and "Z" in m:
                pc_pool.append(np.asarray(m["PC"], dtype=float))
                z_pool.append(np.asarray(m["Z"], dtype=float))
        if not pc_pool:
            continue
        pc, z = np.concatenate(pc_pool), np.concatenate(z_pool)
        bounds = nm.trial_landscape_density(
            pc, z,
            params.hub_boundary_wm_d_deg, params.peri_part_coef,
            params.pro_hub_part_coef, params.non_hub_connector_part_coef,
            params.connector_hub_part_coef,
        )
        out.append((source_lag, target_lags, pc, z, bounds))
    return out


def _apply_cartography_boundaries(
    params: Params,
    all_results: dict[str, dict],
    log: Callable[[str], None],
    out_dir: Path | None = None,
) -> None:
    """Re-derive node-cartography boundaries from pooled PC/Z and re-classify.

    Port of MEApipeline.m's ``autoSetCartographyBoundaries`` step: after every
    recording's metrics are computed, pool the participation coefficient (PC)
    and within-module z-score (Z) across recordings and run
    :func:`nm.trial_landscape_density` to place the six cartography boundaries
    where the data actually clusters, rather than at the fixed
    ``params.peri_part_coef`` etc. Then overwrite ``NdCartDiv`` / ``NCpn*`` for
    every recording at each affected lag. Mutates ``all_results`` in place.

    With ``auto_set_cartography_boundaries_per_lag`` each lag gets its own
    boundaries from that lag's pooled PC/Z (MEApipeline default); otherwise a
    single set from ``cartography_lag_val[0]`` is applied to all lags.
    """
    for source_lag, target_lags, pc_all, z_all, bounds in cartography_landscapes(
            params, all_results):
        if bounds is None:
            log("  Cartography: too few PC/Z values at "
                f"{timescale_folder_display(source_lag, params)}; "
                "keeping fixed boundaries.")
            continue
        hub_b, peri, non_hub_conn, pro_hub, conn_hub = bounds
        log("  Cartography boundaries from "
            f"{timescale_folder_display(source_lag, params)} pooled PC/Z: "
            f"Zhub={hub_b:.3f} peri={peri:.3f} nonHubConn={non_hub_conn:.3f} "
            f"proHub={pro_hub:.3f} connHub={conn_hub:.3f}")

        # Pooled PC/Z landscape scatter with the derived boundaries
        # (TrialLandscapeDensity.m's ZandPC_scatter). MATLAB overwrites a single
        # file per lag, so in per-lag mode the last lag's version is what remains.
        if out_dir is not None:
            from meanap.pipeline.plotting_step4 import plot_density_landscape
            dl_dir = out_dir / "4B_GroupComparisons" / "7_DensityLandscape"
            plot_density_landscape(
                pc_all, z_all, bounds,
                dl_dir / "ZandPC_scatter_with_kmeans_boundaries_.png",
            )

        for lag_key in target_lags:
            for rec in all_results.values():
                m = rec.get(lag_key)
                if not m or "PC" not in m or "Z" not in m:
                    continue
                pc = np.asarray(m["PC"], dtype=float)
                z = np.asarray(m["Z"], dtype=float)
                a_n = len(pc)
                if a_n == 0:
                    continue
                nd_cart_div, pop_num_nc = nm.classify_node_cartography(
                    pc, z, hub_b, peri, non_hub_conn, pro_hub, conn_hub,
                )
                m["NdCartDiv"] = nd_cart_div
                # Store the data-driven boundaries so the per-recording
                # cartography scatter plot draws these (and colours by this
                # NdCartDiv) rather than re-deriving from the fixed params
                # defaults — keeping the plot consistent with the CSVs and the
                # circular cartography plot.
                m["cartographyBoundaries"] = (hub_b, peri, non_hub_conn, pro_hub, conn_hub)
                for i in range(6):
                    m[f"NCpn{i + 1}"] = float(pop_num_nc[i] / a_n)
                    m[f"NCpn{i + 1}count"] = int(pop_num_nc[i])


#: Where phase A's running results are kept. The final artefact *is* the
#: checkpoint — no separate journal to write, clean up, or get out of step with
#: the thing it shadows. Rewritten after each recording rather than appended to,
#: because a JSON object cannot be appended to; the cost is one serialisation
#: per recording, and the benefit is that an interrupted run leaves a valid,
#: readable results file holding everything that finished.
NETMET_FILENAME = "netmet_results.json"


def _netmet_json(all_results: dict) -> dict:
    """The JSON form of the metrics: everything except the adjacency subgraph.

    ``adjMsub`` is dropped because it is a pure function of the stored adjacency
    and ``activeChannelIndex`` — see :func:`_restore_adjm_sub`, which puts it
    back — and it is the largest thing in the dict.
    """
    return {
        rec_name: {
            lag: {k: v for k, v in metrics.items() if k != "adjMsub"}
            for lag, metrics in rec_results.items()
        }
        for rec_name, rec_results in all_results.items()
    }


def _write_netmet(out_dir: Path, all_results: dict) -> None:
    """Checkpoint phase A's results so far. Atomic; safe to call repeatedly."""
    from meanap.pipeline.atomic import atomic_write_json

    atomic_write_json(out_dir / NETMET_FILENAME,
                      _convert_numpy(_netmet_json(all_results)), indent=2)


def _restore_adjm_sub(output_root: Path, recording: str, rec_results: dict) -> bool:
    """Put ``adjMsub`` back for a recording loaded from the checkpoint.

    Phase C draws from it and the JSON does not carry it. Rebuilt from the
    adjacency this run already wrote plus ``activeChannelIndex``, exactly as
    ``compute_network_metrics`` derived it in the first place. ``False`` when the
    adjacency is missing, which makes the recording recompute rather than plot
    from a half-restored state.
    """
    path = output_root / "ExperimentMatFiles" / f"{recording}{ADJM_SUFFIX}"
    if not path.is_file():
        return False
    try:
        with np.load(path) as data:
            for lag_key, metrics in rec_results.items():
                lag = lag_key.replace("mslag", "")
                key = next((k for k in (f"adjM{lag}mslag_raw", f"adjM{lag}mslag")
                            if k in data.files), None)
                active = metrics.get("activeChannelIndex")
                if key is None or active is None:
                    return False
                adj = np.asarray(data[key], dtype=float).copy()
                adj[adj < 0] = 0.0
                adj = np.nan_to_num(adj, nan=0.0)
                idx = np.asarray(active, dtype=int)
                metrics["adjMsub"] = adj[np.ix_(idx, idx)]
    except Exception:                                    # noqa: BLE001
        return False
    return True


def _load_netmet_checkpoint(
    params: Params, output_root: Path, recordings, log,
) -> tuple[dict, dict]:
    """Recordings already finished by an interrupted run: metrics and channels.

    Returns ``({name: results}, {name: channels})``, both empty unless the run
    was asked to continue. A recording is only accepted when its adjacency is
    also present, so what is skipped is genuinely complete.
    """
    if not params.continue_interrupted:
        return {}, {}

    path = output_root / "4_NetworkActivity" / NETMET_FILENAME
    if not path.is_file():
        return {}, {}
    try:
        with open(path) as fh:
            stored = json.load(fh)
    except (OSError, ValueError) as e:
        log(f"  Ignoring an unreadable {NETMET_FILENAME} ({e}) — recomputing.")
        return {}, {}

    wanted = {rec.filename for rec in recordings}
    results: dict = {}
    channels: dict = {}
    for name, rec_results in stored.items():
        if name not in wanted or not rec_results:
            continue
        restored = _to_arrays(rec_results)
        if not _restore_adjm_sub(output_root, name, restored):
            continue
        adjm = output_root / "ExperimentMatFiles" / f"{name}{ADJM_SUFFIX}"
        try:
            with np.load(adjm) as data:
                channels[name] = np.asarray(data["channels"])
        except Exception:                                # noqa: BLE001
            continue
        results[name] = restored
    if results:
        log(f"  Continuing: {len(results)} recording(s) already have network "
            f"metrics — skipping them.")
    return results, channels


def _to_arrays(obj):
    """Undo the array-to-list flattening ``_convert_numpy`` applies for JSON."""
    if isinstance(obj, dict):
        return {k: _to_arrays(v) for k, v in obj.items()}
    if isinstance(obj, list):
        arr = np.asarray(obj)
        return arr if arr.dtype != object else [_to_arrays(v) for v in obj]
    return obj


def _run_step4_network_metrics(
    params: Params,
    recordings: list[RecordingInfo],
    output_root: Path,
    log: Callable[[str], None],
    should_cancel: CancelCheck = None,
    progress: "RunProgress | None" = None,
) -> None:
    log = as_run_log(log, params.verbose_level)
    log("\n=== Step 4: Network Activity ===")
    log.debug(f"  {len(recordings)} recording(s) over a process pool "
              f"(recording workers: {params.recording_workers or 'auto'}); "
              f"lags {', '.join(str(v) for v in params.func_con_lag_val)} ms")

    out_dir = output_root / "4_NetworkActivity"
    out_dir.mkdir(parents=True, exist_ok=True)

    progress = progress or RunProgress()
    progress.begin("step4.compute", items=len(recordings))

    _cancel = (lambda: bool(should_cancel())) if should_cancel else None

    # What an interrupted run already finished. Seeding from it — rather than
    # only skipping — matters for phase B: the cartography boundaries are pooled
    # across the whole batch, so a continued run that saw half of it would place
    # them somewhere the original never would.
    all_results, channels_by_rec = _load_netmet_checkpoint(
        params, output_root, recordings, log)
    todo = [rec for rec in recordings if rec.filename not in all_results]
    for rec in recordings:
        if rec.filename in all_results:
            progress.item_done(rec.filename)

    def _emit(result) -> None:
        """Phase C's callback: log lines, and one step of the bar.

        Deliberately shape-agnostic — the two phases return different tuples,
        and this only needs the ends of them.
        """
        for line in result[-1]:  # log lines are always the last element
            log(line)
        progress.item_done(result[0])

    def _emit_computed(result) -> None:
        """Phase A's callback. Runs in the parent, in completion order, which is
        the only place it is safe to touch the shared dicts or the checkpoint."""
        filename, rec_results, channels_arr, logs = result
        for line in logs:
            log(line)
        if rec_results:
            all_results[filename] = rec_results
            channels_by_rec[filename] = channels_arr
            # Written after every recording so an interrupt costs the one in
            # flight, not the batch. Atomic, so a reader never sees it partial.
            try:
                _write_netmet(out_dir, all_results)
            except OSError as e:
                log(f"  Warning: could not checkpoint {NETMET_FILENAME}: {e}")
        progress.item_done(filename)

    # ── Phase A: parallel compute over recordings (map) ──────────────────────
    check_cancel(should_cancel)
    map_recordings(
        _step4_compute_one,
        [(params, rec, str(output_root)) for rec in todo],
        mem_per_task_gb=_STEP4_MEM_PER_TASK_GB,
        max_workers=params.recording_workers,
        on_result=_emit_computed,
        cancel_check=_cancel,
    )

    # ── Phase B: reduce (serial) ─────────────────────────────────────────────
    # Data-driven node-cartography boundaries: pool PC/Z across every recording
    # and re-derive the cartography boundaries (TrialLandscapeDensity), then
    # re-classify every node. Mirrors MEApipeline.m's autoSetCartographyBoundaries
    # barrier between per-recording ExtractNetMet and calNodeCartography.
    if params.auto_set_cartography_boundaries:
        # out_dir=None suppresses the pooled PC/Z landscape scatter — a figure,
        # and one the bundle's metrics can redraw.
        _apply_cartography_boundaries(
            params, all_results, log,
            out_dir=None if params.express_mode else out_dir)

    # Pool node-level metrics across every recording for the batch-scaled plot
    # bounds.
    batch_bounds = {
        m: _batch_metric_bounds(all_results, m)
        for m in ("ND", "NS", "BC", "PC", "Eloc")
    }

    # ── Phase C: parallel plot over recordings (map) ─────────────────────────
    check_cancel(should_cancel)
    progress.phase_done()
    progress.begin("step4.plot", items=len(recordings))
    plot_tasks = [
        (params, rec, all_results[rec.filename], channels_by_rec[rec.filename],
         str(output_root), batch_bounds)
        for rec in recordings
        if rec.filename in all_results
    ]
    map_recordings(
        _step4_plot_one,
        plot_tasks,
        mem_per_task_gb=_STEP4_MEM_PER_TASK_GB,
        max_workers=params.recording_workers,
        on_result=_emit,
        cancel_check=_cancel,
    )

    try:
        # Already checkpointed after each recording; written once more so a run
        # that skipped every recording still leaves the file in a known state.
        _write_netmet(out_dir, all_results)

        # Export CSVs like MATLAB's saveNetMet.m
        rec_rows = []
        node_rows = []
        for rec in recordings:
            if rec.filename not in all_results:
                continue
            rec_results = all_results[rec.filename]
            channels_arr = channels_by_rec.get(rec.filename)
            # A sorted run's nodes are units; name them beside their electrode.
            unit_ids = _unit_ids_for(params, output_root, rec.filename)
            for lag, metrics in rec_results.items():
                base_info = {"FileName": rec.filename, "Grp": rec.group, "DIV": rec.div, "Lag": lag}
                
                rec_row = dict(base_info)
                node_metrics = {}
                
                for k, v in metrics.items():
                    if k == "adjMsub" or k in _NMF_NON_NODE_KEYS:
                        continue
                    is_array = isinstance(v, (list, np.ndarray))
                    if not is_array or (is_array and np.size(v) <= 1):
                        val = v[0] if is_array and np.size(v) == 1 else v
                        rec_row[k] = val
                    else:
                        node_metrics[k] = v
                        
                rec_rows.append(rec_row)
                
                if node_metrics:
                    # Determine number of nodes from one of the arrays
                    num_nodes = len(next(iter(node_metrics.values())))

                    # ``Channel`` must be the real electrode ID, matching
                    # saveNetMet.m's ``Info.channels(activeNodeIndices)`` — not
                    # the node's position among the active nodes. Only the
                    # active nodes get a row, so index the recording's channel
                    # list through activeChannelIndex (0-based, as set by
                    # compute_network_metrics).
                    active_idx = metrics.get("activeChannelIndex")
                    if channels_arr is not None and active_idx is not None:
                        channel_ids = np.asarray(channels_arr).ravel()[
                            np.asarray(active_idx, dtype=int)
                        ]
                    else:
                        channel_ids = None

                    for ch in range(num_nodes):
                        node_row = dict(base_info)
                        node_row["Channel"] = (
                            channel_ids[ch] if channel_ids is not None else ch + 1
                        )
                        if unit_ids is not None and active_idx is not None:
                            node_row["Unit"] = unit_ids[int(np.asarray(active_idx)[ch])]
                        for k, v_arr in node_metrics.items():
                            if len(v_arr) == num_nodes:
                                node_row[k] = v_arr[ch]
                        node_rows.append(node_row)
                        
        if rec_rows:
            pd.DataFrame(rec_rows).to_csv(out_dir / "NetworkActivity_RecordingLevel.csv", index=False)
        if node_rows:
            pd.DataFrame(node_rows).to_csv(out_dir / "NetworkActivity_NodeLevel.csv", index=False)
            
    except Exception as e:
        log(f"  Warning: could not save network metrics results: {e}")

    if params.compute_spatiotemporal and params.spatiotemporal_null_model:
        from meanap.pipeline.plotting_step4 import write_spatiotemporal_model_outputs
        try:
            write_spatiotemporal_model_outputs(
                all_results, out_dir, draw=not params.express_mode, log=log)
        except Exception as e:
            log(f"  Warning: could not write the spatiotemporal model comparison: {e}")

    progress.phase_done()
    progress.begin("batch", items=1)

    if not params.express_mode:
        log("  Generating group comparison plots...")
        from meanap.pipeline.channel_layout import fixed_electrode_count
        from meanap.pipeline.plotting_step4 import plot_step4_group_comparisons
        try:
            plot_step4_group_comparisons(
                recordings,
                all_results,
                out_dir,
                params.custom_grp_order,
                timescale=timescale_kind(params),
                n_electrodes=fixed_electrode_count(params),
            )
        except Exception as e:
            log(f"  Warning: failed to generate group comparison plots: {e}")

    progress.phase_done()
    log("  Step 4 complete.")
