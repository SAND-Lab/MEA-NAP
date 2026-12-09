"""A local web viewer for a ``.meanap`` bundle.

Express mode ships data instead of pictures; this serves the pictures back on
demand. The front end is HTML so the figures live where people already read
things, and so vector output is a click away rather than a file dialog; the
back end is the same Python that drew them in the pipeline, so what you see is
what the pipeline would have produced — the pixel-parity tests cover exactly
that path.

Deliberately stdlib-only (``http.server``): a viewer that needs a web framework
installed is a viewer a collaborator won't run. Bound to loopback by default,
because the bundle is unpublished research data and nothing here authenticates
anyone.

Endpoints
---------
``GET /``                     the page
``GET /api/manifest``         recordings, lags, figures, families, comparisons, controls
``GET /api/figure``           one network figure, restyled per the query string
``GET /api/activity``         one step-2 activity figure (raster, heatmap, …)
``GET /api/comparison``       one 2B/4B comparison figure, by facet
``GET /api/lagseries``        one across-lag figure (metric vs lag, roles per lag)
``GET /api/family``           a family's thumbnails (renders once, then cached)
``GET /api/asset``            a file from the render cache

``/api/comparison`` is what makes the batch comparisons navigable. A three-lag
run's 4B set is 274 small multiples, and ``/api/family`` can only hand over all
of them at once; each is one metric at one lag, so it has an address —
``family``, ``level``, ``split``, ``lag``, ``metric`` — and the page asks for
the one it is showing.

The styling controls apply to the spatial network plots only, so ``/api/family``
ignores them and the page hides the panel for gallery views rather than
offering knobs that do nothing.
"""

from __future__ import annotations

import json
import mimetypes
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from meanap.pipeline.bundle import is_bundle, open_bundle
from meanap.pipeline.figure_output import DEFAULT_THUMBNAIL_DPI
from meanap.pipeline.render import (
    available_activity_figures, available_comparison_families, available_figures,
    available_spike_check_figures, render_spike_check_figure, figure_variants,
    signal_quality_summary,
    activity_figure_variants,
    available_sorting_check_figures, available_stim_check_figures,
    available_edge_check_lags, render_edge_check_figure,
    available_subnetwork_figures, celltype_network_group, recording_markers, render_subnetwork_figure,
    available_group_families, available_lag_series, available_stats_figures,
    available_stats_lags, cached_comparison_figure, cached_stats_figure,
    cached_figure, cached_lag_series_figure, comparison_axes, gallery, load_context,
    render_activity_figure,
    available_trace_figures, trace_figure_path,
    available_stim_figures, render_stim_figures, stim_figure_path,
)
from meanap.pipeline.render_cache import RenderCache
from meanap.viewer.controls import (
    comparison_control_schema, control_schema, parse_comparison_overrides,
    parse_activity_overrides, parse_overrides,
)
from meanap.viewer.page import PAGE_HTML

__all__ = ["ViewerService", "serve"]

#: Formats a client may request. Anything else is rejected rather than passed
#: to matplotlib, whose error for an unknown suffix is not user-facing.
ALLOWED_FORMATS = ("png", "svg", "pdf")


class ViewerService:
    """Bundle + render cache + the queries the HTTP layer needs.

    Separated from the request handler so it can be driven directly in tests
    without a socket, and so a GUI could embed the same logic behind a
    ``QWebEngineView`` without going through HTTP at all.
    """

    def __init__(self, source: Path | str):
        source = Path(source)
        self._bundle = open_bundle(source) if is_bundle(source) else None
        root = self._bundle.root if self._bundle is not None else source
        self.ctx = load_context(self._bundle if self._bundle is not None else root)
        self.cache = RenderCache.in_temp()
        self.source = source

    # ── cell tracking ────────────────────────────────────────────────────────

    def _tracking_dir(self) -> Path | None:
        root = self._bundle.root if self._bundle is not None else Path(self.source)
        for candidate in (root / "CellTracking", root):
            if (candidate / "payload").is_dir():
                return candidate
        return None

    def tracking(self) -> dict:
        """Chains this run tracked, with the numbers needed to choose one.

        Ordered by separability rather than match rate: the two disagree, and
        the chain that tracks the fewest cells can be the one whose matches are
        most trustworthy.
        """
        root = self._tracking_dir()
        if root is None:
            return {"available": False, "chains": []}

        summary = {}
        summary_path = root / "summary.json"
        if summary_path.is_file():
            summary = json.loads(summary_path.read_text())

        chains = []
        for payload_path in sorted((root / "payload").glob("*.json")):
            key = payload_path.stem
            meta_path = root / "chains" / f"{key}.json"
            meta = json.loads(meta_path.read_text()) if meta_path.is_file() else {}
            quality = meta.get("quality") or {}
            network = meta.get("network") or {}
            chains.append({
                "chain": key,
                # cells tracked into at least two days — what the network view
                # can draw. ``allDayCells`` is the stricter all-days count.
                "networkCells": network.get("nCells", network.get("nShared", 0)),
                "allDayCells": network.get("nShared", 0),
                "nStability": len(meta.get("network_stability") or []),
                "divs": meta.get("divs", []),
                "genotype": meta.get("genotype", ""),
                "prep": meta.get("prep", ""),
                "registered": bool(meta.get("registered", False)),
                "measuredShiftPx": meta.get("measured_shift_px"),
                "separability": quality.get("separability"),
                "coverage": quality.get("coverage"),
                "persistence": quality.get("persistence"),
                "warnings": quality.get("warnings", []),
                # immunostaining labels, when the run has them; the chain list
                # filters on these without opening the multi-MB payloads
                "cellTypes": {
                    "markers": (meta.get("cell_types") or {}).get("markers", []),
                    "labelledDivs": (meta.get("cell_types") or {}).get("labelled_divs", []),
                },
            })
        chains.sort(key=lambda c: (c["separability"] is None,
                                   -(c["separability"] or 0)))
        return {"available": True, "summary": summary, "chains": chains}

    def tracking_overview(self) -> dict:
        """Dataset-level tracking numbers, for the plots that span chains.

        All of it comes out of ``CellTracking/chains/*.json``, which the bundle
        already carries -- no extra data has to travel for these.
        """
        root = self._tracking_dir()
        if root is None:
            return {"available": False}

        pairs, chains = [], []
        for meta_path in sorted((root / "chains").glob("*.json")):
            meta = json.loads(meta_path.read_text())
            quality = meta.get("quality") or {}
            rates = [v.get("frac_of_smaller") for v in (meta.get("pairwise") or {}).values()]
            rates = [r for r in rates if r is not None]
            chains.append({
                "chain": meta.get("chain", meta_path.stem),
                "genotype": meta.get("genotype", ""),
                "prep": meta.get("prep", ""),
                "registered": bool(meta.get("registered", False)),
                "shiftPx": meta.get("measured_shift_px"),
                "medianMatch": (sorted(rates)[len(rates) // 2] if rates else None),
                "separability": quality.get("separability"),
                "coverage": quality.get("coverage"),
                "persistence": quality.get("persistence"),
                "nCells": quality.get("n_cells"),
                "nFingerprints": quality.get("n_fingerprints"),
            })
            for name, v in (meta.get("pairwise") or {}).items():
                pairs.append({
                    "chain": meta.get("chain", meta_path.stem),
                    "genotype": meta.get("genotype", ""),
                    "divGap": v.get("div_gap"),
                    "rate": v.get("frac_of_smaller"),
                    "registered": bool(meta.get("registered", False)),
                })

        summary = {}
        summary_path = root / "summary.json"
        if summary_path.is_file():
            summary = json.loads(summary_path.read_text())
        return {"available": True, "summary": summary,
                "chains": chains, "pairs": pairs,
                "threshold": summary.get("tracked_threshold", 0.10),
                "gatePx": summary.get("min_shift_px", 16.0)}

    def tracking_network(self, chain: str) -> dict:
        """One chain's tracked-cell network and its day-pair stability.

        Read from ``chains/<chain>.json`` rather than the per-cell payload: it
        is a few tens of kB against a couple of megabytes, and nothing here
        needs the traces.
        """
        root = self._tracking_dir()
        if root is None:
            raise FileNotFoundError("this run has no cell-tracking results")
        path = (root / "chains" / f"{chain}.json").resolve()
        if not path.is_file() or (root / "chains").resolve() not in path.parents:
            raise FileNotFoundError(f"no chain named {chain!r}")
        meta = json.loads(path.read_text())
        return {"chain": chain,
                "divs": meta.get("divs", []),
                "network": meta.get("network") or {},
                "stability": meta.get("network_stability") or [],
                "metricStability": meta.get("network_metric_stability") or [],
                "cellTypes": meta.get("cell_types") or {},
                "overrides": self.tracking_overrides(chain)}

    def _development_table(self):
        """``TrackedCellMetrics.csv`` with today's cell-type decisions applied.

        The table is cached on its modification time. The calls are re-read
        on every request, because a decision saved a moment ago must show,
        and on a bundle the table itself is never rewritten.
        """
        from meanap.catnap.tracking.development import (
            TRACKED_METRICS_CSV, apply_final_calls, read_final_calls, read_table)

        root = self._tracking_dir()
        path = root / TRACKED_METRICS_CSV if root is not None else None
        if path is None or not path.is_file():
            return None
        stamp = path.stat().st_mtime
        cached = getattr(self, "_dev_cache", None)
        if cached is None or cached[0] != stamp:
            self._dev_cache = (stamp, read_table(path))
        final = self._final_csv_path()
        if final is None or not final.is_file():
            return self._dev_cache[1]
        return apply_final_calls(self._dev_cache[1], read_final_calls(final))

    def tracking_development(self, metric: str | None = None, lag: str | None = None,
                             measure: str | None = None) -> dict:
        """Tracked cells and their cell types, for the development view.

        Without *metric*: the cell-days (one per tracked cell and day), the
        metrics on offer, and each type's member rows, for every cell-type
        definition. With *metric*: that metric's value on each of those
        cell-days, for one lag and measure, plus the run's saved statistics
        for it.

        Membership comes from the same functions the static figures use, so
        the two cannot disagree on who is which type.
        """
        import numpy as np
        import pandas as pd

        from meanap.catnap.tracking import development_plots as dp

        df = self._development_table()
        if df is None:
            return {"available": False}
        lags = list(dict.fromkeys(df["Lag"].dropna())) if "Lag" in df else []
        measures = (list(dict.fromkeys(df["ActivityType"].dropna()))
                    if "ActivityType" in df else [])
        base = df
        if lags:
            base = base[base["Lag"] == lags[0]]
        if measures:
            base = base[base["ActivityType"] == measures[0]]
        base = base.reset_index(drop=True)

        if metric is not None:
            return self._development_metric(df, base, metric, lag or (lags[0] if lags else None),
                                            measure or (measures[0] if measures else None))

        params = self.ctx.params if getattr(self, "ctx", None) is not None else None
        from meanap.catnap.celltype_comparisons import comparison_group_spec
        group_spec = comparison_group_spec(params)
        order = list(getattr(params, "custom_grp_order", None) or [])
        present = list(dict.fromkeys(base["Grp"].astype(str)))
        groups = [g for g in order if g in present] + sorted(g for g in present if g not in order)

        root = self._tracking_dir()
        activity_cols = []
        act_csv = root.parent / "2_NeuronalActivity" / "TwoPhotonActivity_NodeLevel.csv"
        if act_csv.is_file():
            activity_cols = list(pd.read_csv(act_csv, nrows=0).columns)
        act, net = dp.metric_columns(base, activity_cols)
        labels = dp._labels(measures[0] if measures else None)

        chains = list(dict.fromkeys(base["chain"]))
        chain_ix = {c: i for i, c in enumerate(chains)}
        grp_ix = {g: i for i, g in enumerate(groups)}
        definitions = []
        for d in dp.type_definitions(dp.markers_in(base), group_spec):
            members = dp.memberships(base, d)
            if len(members) < 2:
                continue
            definitions.append({"name": d.name, "types": [
                {"name": t, "expr": d.types[t],
                 "colour": dp.TYPE_COLOURS[i % len(dp.TYPE_COLOURS)],
                 "rows": np.flatnonzero(mask).tolist()}
                for i, (t, mask) in enumerate(members.items())]})

        stats_dir = root / dp.OUT_DIR
        stats_file = stats_dir / "Stats_MixedModel.csv"
        final = self._final_csv_path()
        return {
            "available": True,
            "groups": groups, "lags": lags, "measures": measures,
            "metrics": ([{"key": k, "label": labels.get(k, k), "block": "Activity"} for k in act]
                        + [{"key": k, "label": labels.get(k, k), "block": "Network"}
                           for k in net]),
            "chains": chains,
            "rows": {
                "chain": [chain_ix[c] for c in base["chain"]],
                "cluster": base["cluster"].astype(int).tolist(),
                "grp": [grp_ix[str(g)] for g in base["Grp"]],
                "div": base["DIV"].astype(float).tolist(),
                "divRecorded": base["DIVrecorded"].astype(int).tolist(),
                "byPosition": (base["dayVia"] != "roicat").astype(int).tolist()
                if "dayVia" in base else [0] * len(base),
            },
            "definitions": definitions,
            "stats": stats_file.is_file(),
            # decisions saved after the statistics were computed are in the plots
            # but not in the saved tables
            "statsStale": bool(stats_file.is_file() and final is not None and final.is_file()
                               and final.stat().st_mtime > stats_file.stat().st_mtime),
        }

    def _development_metric(self, df, base, metric: str, lag, measure) -> dict:
        import numpy as np
        import pandas as pd

        from meanap.catnap.tracking import development_plots as dp

        if metric not in df.columns or metric.startswith("celltype_"):
            raise ValueError(f"no metric {metric!r} in the tracked-cell table")
        sel = df
        if lag is not None and "Lag" in df:
            sel = sel[sel["Lag"] == lag]
        if measure is not None and "ActivityType" in df:
            sel = sel[sel["ActivityType"] == measure]
        keys = ["chain", "cluster", "DIVrecorded"]
        values = base[keys].merge(sel[keys + [metric]], on=keys, how="left")[metric]
        out = {"metric": metric, "lag": lag, "measure": measure,
               "values": [None if not np.isfinite(v) else float(v)
                          for v in values.to_numpy(dtype=float)],
               "mixed": [], "within": []}
        root = self._tracking_dir()
        for key, name in (("mixed", "Stats_MixedModel.csv"), ("within", "Stats_WithinChain.csv")):
            path = root / dp.OUT_DIR / name
            if not path.is_file():
                continue
            t = pd.read_csv(path, dtype={"Lag": str, "ActivityType": str})
            t = t[t["metric"] == metric]
            if measure is not None and "ActivityType" in t:
                t = t[t["ActivityType"] == measure]
            # activity rows carry no lag; network rows only the one asked for
            if "Lag" in t and "block" in t:
                t = t[(t["block"] == "Activity") | (t["Lag"] == lag)]
            out[key] = json.loads(t.to_json(orient="records"))
        return out

    def tracking_page(self, chain: str) -> str:
        """The per-cell page, rebuilt from the payload the bundle carries.

        Served pages can save cell-type decisions back through
        :meth:`set_tracking_override`; a page opened as a file cannot.
        """
        from meanap.catnap.tracking.viewer import render_page

        return render_page(self.tracking_payload(chain), editable=True)

    # ── cell-type decisions ──────────────────────────────────────────────────

    def _overrides_path(self) -> Path | None:
        """Where manual cell-type decisions are kept.

        In the run's ``CellTracking`` folder for a folder; beside the file for a
        bundle, which is opened read-only and must not be rewritten.
        """
        from meanap.catnap.tracking.celltypes import OVERRIDES_FILE

        if self._bundle is not None:
            src = Path(self.source)
            return src.with_name(src.stem + "." + OVERRIDES_FILE)
        root = self._tracking_dir()
        return None if root is None else root / OVERRIDES_FILE

    def _final_csv_path(self) -> Path | None:
        from meanap.catnap.tracking.celltypes import FINAL_CSV

        if self._bundle is not None:
            src = Path(self.source)
            return src.with_name(src.stem + "." + FINAL_CSV)
        root = self._tracking_dir()
        return None if root is None else root / FINAL_CSV

    def tracking_overrides(self, chain: str) -> dict:
        from meanap.catnap.tracking.celltypes import load_overrides

        path = self._overrides_path()
        return load_overrides(path).get(chain, {}) if path else {}

    def set_tracking_override(self, body: dict) -> dict:
        """Record one decision: ``{chain, cluster, marker, value}``.

        Every field is checked against the run before anything is written, since
        the request comes from a page and the file is a research record.
        """
        from meanap.catnap.tracking.celltypes import (
            CELLS_CSV, OVERRIDE_VALUES, load_overrides, set_override, write_final_csv)

        root = self._tracking_dir()
        if root is None:
            raise FileNotFoundError("this run has no cell-tracking results")
        chain = str(body.get("chain") or "")
        meta_path = (root / "chains" / f"{chain}.json").resolve()
        if not chain or (root / "chains").resolve() not in meta_path.parents \
                or not meta_path.is_file():
            raise ValueError(f"no chain named {chain!r}")
        markers = ((json.loads(meta_path.read_text()).get("cell_types") or {})
                   .get("markers") or [])
        marker = body.get("marker")
        if marker not in markers:
            raise ValueError(f"{chain} has no marker {marker!r}; it has {markers}")
        try:
            cluster = int(body.get("cluster"))
        except (TypeError, ValueError):
            raise ValueError("cluster must be an integer") from None
        value = body.get("value")
        if value is not None and value not in OVERRIDE_VALUES:
            raise ValueError(f"value must be one of {OVERRIDE_VALUES} or null")
        note = str(body.get("note") or "")[:500]

        path = self._overrides_path()
        saved = set_override(path, chain, cluster, marker, value, note=note)
        final = self._final_csv_path()
        if final is not None:
            write_final_csv(root / CELLS_CSV, load_overrides(path), final)
            if self._bundle is None:
                from meanap.catnap.tracking.development import refresh_cell_types

                refresh_cell_types(root, final)
        return {"chain": chain, "overrides": saved, "file": str(path)}

    def tracking_payload(self, chain: str) -> dict:
        root = self._tracking_dir()
        if root is None:
            raise FileNotFoundError("this run has no cell-tracking results")
        path = (root / "payload" / f"{chain}.json").resolve()
        # the chain name arrives from a query string, so confine it to the folder
        if not path.is_file() or (root / "payload").resolve() not in path.parents:
            raise FileNotFoundError(f"no tracking payload for {chain!r}")
        payload = json.loads(path.read_text())
        payload["overrides"] = self.tracking_overrides(chain)
        return payload

    def close(self) -> None:
        self.cache.close()
        if self._bundle is not None:
            self._bundle.close()

    # ── queries ──────────────────────────────────────────────────────────────

    def manifest(self) -> dict:
        recordings = []
        quality = signal_quality_summary(self.ctx)
        for name, rec in self.ctx.recordings.items():
            lags = self.ctx.lags(name)
            recordings.append({
                "name": name, "group": rec.group, "div": rec.div, "lags": lags,
                # Acquisition frame rate, read from this recording's own
                # ops.npy during the run. Per recording rather than per run:
                # a calcium imaging batch routinely mixes rates, and no setting records it.
                # None for ephys, and for bundles written before it was saved.
                "fs": self.ctx.sampling_rates.get(name),
                "figures": {
                    str(lag): [
                        {"name": f.name, "label": f.label,
                         # Which scalings this plot has here: only the spatial
                         # network plots have any, and only when the batch
                         # bounds their size metric needs were pooled.
                         "variants": figure_variants(
                             self.ctx, name, lag, f.name.format(lag=lag))}
                        for f in available_figures(self.ctx, name, lag)]
                    for lag in lags
                },
                # Step-2 figures are per recording, not per lag — a separate
                # list rather than a lag key, so the page can show them once.
                "activity": [{"name": f.name, "label": f.label,
                              # The raster and heatmaps carry a panel per scale.
                              "variants": activity_figure_variants(self.ctx, name, f.name)}
                             for f in available_activity_figures(self.ctx, name)],
                # Step 1's verdict on whether the voltage holds spikes at
                # all; None when the check did not run. The viewers warn on
                # n_spiking == 0, since everything below it is then noise.
                "signal_quality": quality.get(name),
                # Step-1 checks are per recording too. Listed separately from
                # the step-2 activity set because they answer a different
                # question — did detection work — and a reader looking for that
                # should not have to find it among the rasters.
                "spike_checks": [{"name": f.name, "label": f.label}
                                 for f in available_spike_check_figures(
                                     self.ctx, name)],
                # The same question for a run whose spikes came from a sorter.
                "sorting_checks": [{"name": f.name, "label": f.label}
                                   for f in available_sorting_check_figures(
                                       self.ctx, name)],
                # And whether the stimuli were found where they were given.
                "stim_checks": [{"name": f.name, "label": f.label}
                                for f in available_stim_check_figures(self.ctx, name)],
                # CAT-NAP peak-detection traces. Per recording like the step-1
                # checks and answering the same question — did detection work —
                # but *carried* in the bundle rather than redrawn, since they
                # need fluorescence the bundle does not hold.
                "traces": [{"name": f.name, "label": f.label}
                           for f in available_trace_figures(self.ctx, name)],
                # MEA-Stim figures. Redrawn from the payloads the stim step
                # saves; a bundle from before those existed shows the pictures
                # it carries instead. Empty for a run without stimulation.
                "stim": [{"name": f.name, "label": f.label}
                         for f in available_stim_figures(self.ctx, name)],
                # One per lag, and usually empty: these only exist when the run
                # had thresholding checks switched on.
                "edge_checks": available_edge_check_lags(self.ctx, name),
                # Per lag, like the network figures — a cell type's role can
                # differ between lags, so these are addressed the same way.
                # "group" heads the 4A figures redrawn on one cell type's
                # network ("Mecp2+ network"), so a viewer can fold them.
                "subnetworks": {
                    str(lag): [{"name": f.name, "label": f.label,
                                "group": celltype_network_group(f.name)}
                               for f in available_subnetwork_figures(
                                   self.ctx, name, lag)]
                    for lag in lags
                },
                # The markers with cell-type figures here, for the viewers'
                # recording filter. Empty for a run without cell-type calls.
                "markers": recording_markers(self.ctx, name, lags),
            })
        return {
            "source": self.source.name,
            # A folder cannot be exported: it already is one.
            "can_export": self._bundle is not None,
            "mode": self.ctx.mode,
            # Which pipeline version produced this. Read from the run's own
            # stamp, not from the code doing the viewing — a bundle is often
            # opened by someone on a different version than the one that made
            # it, and it is the maker's that explains the numbers.
            "produced_by": self._produced_by(),
            "recordings": recordings,
            "families": [{"key": f.key, "label": f.label}
                         for f in available_group_families(self.ctx)],
            "comparisons": self.comparisons(),
            "lag_series": self.lag_series(),
            "stats": self.stats(),
            # The settings this run used, grouped and with the non-defaults
            # marked. From the bundle's own params.json, which is already
            # redacted at write time; summarise_params redacts again for a
            # folder, whose copy is not.
            "params": self._params_summary(),
            # Defaults read off the run's own styling, so the panel opens
            # showing what drew these figures rather than a generic set — and
            # so a request that changes one control leaves the rest as the run
            # had them (see meanap.viewer.controls).
            "controls": control_schema(self.run_style()),
            "comparison_controls": comparison_control_schema(),
            "formats": list(ALLOWED_FORMATS),
        }

    def run_params(self):
        """The :class:`~meanap.params.Params` the run was made with, or ``None``.

        A bundle's are already redacted (see :mod:`meanap.pipeline.bundle`).
        """
        return self._bundle.params if self._bundle is not None else self.ctx.params

    def run_style(self):
        """The :class:`NetworkStyle` this run's own figures were drawn with.

        The baseline for everything the styling panel does: the schema's
        defaults, and the values a request is read against. Public because the
        request handler needs it too.
        """
        from meanap.network_plot import NetworkStyle

        return NetworkStyle.for_run(self.ctx.params)

    def _params_summary(self) -> dict | None:
        """What the run was configured with, or ``None`` if it didn't record it."""
        from meanap.params_summary import summarise_params

        params = self._bundle.params if self._bundle is not None else self.ctx.params
        if params is None:
            return None
        unknown = (dict.fromkeys(self._bundle.unknown_param_keys)
                   if self._bundle is not None else {})
        return summarise_params(params, unknown=unknown).as_dict()

    def comparisons(self) -> list[dict]:
        """The facets behind the comparison tab: one entry per family.

        These families are the half-violin sets (4B network metrics, 2B
        activity metrics from either pipeline), which are one metric per
        figure and therefore selectable. The gallery families in ``families`` above stay as they
        are — nothing there has an address to select by.
        """
        out = []
        for fam in available_comparison_families(self.ctx):
            axes = comparison_axes(self.ctx, fam.key)
            out.append({
                "key": axes.family,
                "label": axes.label,
                "lags": list(axes.lags),
                "levels": [
                    {"key": level.key, "label": level.label,
                     "metrics": [{"name": m.key, "label": m.label}
                                 for m in level.metrics]}
                    for level in axes.levels
                ],
                "splits": [{"key": s.key, "label": s.label} for s in axes.splits],
            })
        return out

    def stats(self) -> list[dict]:
        """The step-5 figures, grouped by analysis, one entry per lag.

        Empty when the run has never been through the statistics step, and the
        tab is then hidden rather than shown offering nothing. The figures are
        redrawn from the tables the step wrote, which a bundle carries in full,
        so this works on a bundle exactly as on a folder.
        """
        from meanap.stats.figures import FIGURE_GROUPS

        labels = {key: label for key, label, _prefix in FIGURE_GROUPS}
        out = []
        for lag in available_stats_lags(self.ctx):
            figures = available_stats_figures(self.ctx, lag)
            if not figures:
                continue
            groups: list[dict] = []
            for key, label, _prefix in FIGURE_GROUPS:
                members = [f for f in figures if f.group == key]
                if members:
                    groups.append({
                        "key": key, "label": labels.get(key, key),
                        "figures": [{"key": f.key, "label": f.label,
                                     "caption": f.caption} for f in members],
                    })
            out.append({"lag": lag, "groups": groups})
        return out

    def stats_figure(self, lag: str, key: str, *, fmt: str, thumbnail: bool,
                     overrides: dict) -> Path:
        """One statistics figure, by lag and key. Cached like the rest."""
        path, _ = cached_stats_figure(
            self.ctx, self.cache, lag, key, fmt=fmt,
            dpi=DEFAULT_THUMBNAIL_DPI if thumbnail else None,
            overrides=overrides or None,
        )
        return path

    def lag_series(self) -> list[dict]:
        """The across-lag sets: graph metrics vs lag, and cartography per lag.

        Empty on a single-lag run — a curve through one point says nothing, so
        the tab is not offered rather than shown empty.
        """
        return [
            {"key": series.key, "label": series.label, "keyed_by": series.keyed_by,
             "options": [{"key": c.key, "label": c.label} for c in choices]}
            for series, choices in available_lag_series(self.ctx)
        ]

    def lag_series_figure(self, series: str, key: str, *,
                          fmt: str, thumbnail: bool, overrides: dict) -> Path:
        """One across-lag figure, by set and key. Cached like the rest."""
        path, _ = cached_lag_series_figure(
            self.ctx, self.cache, series, key, fmt=fmt,
            dpi=DEFAULT_THUMBNAIL_DPI if thumbnail else None,
            overrides=overrides or None,
        )
        return path

    def comparison(self, family: str, level: str, split: str, metric: str, *,
                   lag: int | None, fmt: str, thumbnail: bool,
                   overrides: dict) -> Path:
        """One comparison figure, by address. Cached like the 4A figures.

        The overrides here are the *comparison* controls (age and group
        colours), not the Network Viewer ones — a violin plot reads no node
        size or edge threshold, so those are neither accepted nor offered.
        """
        path, _ = cached_comparison_figure(
            self.ctx, self.cache, family, level, split, metric, lag=lag, fmt=fmt,
            dpi=DEFAULT_THUMBNAIL_DPI if thumbnail else None,
            overrides=overrides or None,
        )
        return path

    def figure(self, recording: str, lag: int, name: str, *,
               fmt: str, overrides: dict, thumbnail: bool,
               variant: str = "plain") -> Path:
        path, _ = cached_figure(
            self.ctx, self.cache, recording, lag, name, fmt=fmt,
            dpi=DEFAULT_THUMBNAIL_DPI if thumbnail else None,
            overrides=overrides or None, variant=variant,
        )
        return path

    def edge_histogram(self, recording: str, lag: int, name: str, *,
                       overrides: dict, variant: str = "plain") -> dict:
        """Where a network figure's edge-weight histogram sits, for dragging.

        ``{"histogram": None}`` when the figure has none (every edge drawn at
        its width, or a figure of two panels). Otherwise the bars' box as
        fractions of the figure ``[x0, y0, x1, y1]`` and the weights at its two
        ends: the page maps a drag along it onto a weight with these alone.
        """
        from meanap.native import output
        from meanap.viewer.live import live_figure

        live = live_figure(self, "network", recording, name, lag=lag,
                           overrides=overrides or None, variant=variant)
        painter = getattr(live.figure, "painter", None)
        if painter is None or not getattr(painter, "has_histogram", False):
            return {"histogram": None}
        output.render_image(painter)          # lays the key out, placing the bars
        box = painter.histogram_rect
        if box is None:
            return {"histogram": None}
        width, height = painter.size
        low, high = painter.histogram_range
        return {"histogram": {
            "rect": [box.left() / width, box.top() / height,
                     box.right() / width, box.bottom() / height],
            "low": float(low), "high": float(high),
            "cutoff": float(painter.scene.edge_cutoff),
            "weights": len(painter.scene.all_edge_weight),
        }}

    def activity_figure(self, recording: str, name: str, *,
                        fmt: str, overrides: dict) -> Path:
        """One step-2 activity figure. Cached like the network ones."""
        from meanap.pipeline.render_cache import bundle_identity, cache_key

        key = cache_key(bundle_identity(self.ctx.root), f"act:{recording}:{name}",
                        fmt=fmt, dpi=None, overrides=overrides)
        files, _ = self.cache.get_or_render(
            key,
            lambda dest: [render_activity_figure(
                self.ctx, recording, name, dest, fmt=fmt,
                overrides=overrides or None)],
        )
        return files[0]

    def spike_check_figure(self, recording: str, name: str, *,
                           fmt: str) -> Path:
        """One step-1 check figure. No overrides — see render_spike_check_figure."""
        from meanap.pipeline.render_cache import bundle_identity, cache_key

        key = cache_key(bundle_identity(self.ctx.root), f"chk:{recording}:{name}",
                        fmt=fmt, dpi=None, overrides={})
        files, _ = self.cache.get_or_render(
            key,
            lambda dest: [render_spike_check_figure(
                self.ctx, recording, name, dest, fmt=fmt)],
        )
        return files[0]

    def stim_figure(self, recording: str, name: str) -> Path:
        """One stimulation figure. The recording's whole set is drawn at once
        and cached: they come from the same two payloads, and the shuffle
        test's random draws depend on drawing them in the pipeline's order."""
        from meanap.pipeline.render_cache import bundle_identity, cache_key

        if name not in {f.name for f in available_stim_figures(self.ctx, recording)}:
            raise FileNotFoundError(f"no stimulation figure {name!r} for {recording}")
        key = cache_key(bundle_identity(self.ctx.root), f"stim:{recording}",
                        fmt="png", dpi=None, overrides={})
        root = self.cache.path_for(key)
        files, _ = self.cache.get_or_render(
            key, lambda dest: render_stim_figures(self.ctx, recording, dest))
        return stim_figure_path(self.ctx, recording, name, files, root)

    def _produced_by(self) -> dict:
        """The run's version stamp, or ``{}`` for a run made before stamping."""
        from meanap.params import PARAMS_FILENAME, params_version_stamp

        return params_version_stamp(self.ctx.root / PARAMS_FILENAME)

    def trace_figure(self, recording: str, name: str) -> Path:
        """One packed calcium imaging trace figure. No cache and no format choice: the file
        is served as it was saved, because there is nothing to re-render it
        from."""
        return trace_figure_path(self.ctx, recording, name)

    def edge_check_figure(self, recording: str, lag: int, *, fmt: str) -> Path:
        """One step-3 thresholding check. No overrides, like the step-1 ones."""
        from meanap.pipeline.render_cache import bundle_identity, cache_key

        key = cache_key(bundle_identity(self.ctx.root),
                        f"edge:{recording}:{lag}", fmt=fmt, dpi=None, overrides={})
        files, _ = self.cache.get_or_render(
            key,
            lambda dest: [render_edge_check_figure(
                self.ctx, recording, lag, dest, fmt=fmt)],
        )
        return files[0]

    def subnetwork_figure(self, recording: str, lag: int, name: str, *,
                          fmt: str) -> Path:
        """One per-recording cell-type subnetwork figure."""
        from meanap.pipeline.render_cache import bundle_identity, cache_key

        key = cache_key(bundle_identity(self.ctx.root),
                        f"subnet:{recording}:{lag}:{name}",
                        fmt=fmt, dpi=None, overrides={})
        files, _ = self.cache.get_or_render(
            key,
            lambda dest: [render_subnetwork_figure(
                self.ctx, recording, lag, name, dest, fmt=fmt)],
        )
        return files[0]

    def export(self) -> dict:
        """Draw this bundle out into an ordinary output folder.

        For sending results to someone with no MEA-NAP: they get the figures as
        files and a self-contained ``report.html`` to browse them with. Only
        meaningful when the viewer was opened on a bundle — pointed at a folder
        there is nothing to unpack.
        """
        from meanap.pipeline.export import export_output_folder

        if self._bundle is None:
            raise ValueError(
                "This viewer is showing an output folder, not a bundle, so "
                "there is nothing to export — the folder is already the folder.")
        from meanap.pipeline.export import default_export_dest

        # Beside the bundle file the user opened, not beside its extracted copy.
        result = export_output_folder(
            self._bundle, default_export_dest(self.source), log=lambda m: None)
        return {
            "dest": str(result.dest),
            "figures": result.figures,
            "report": str(result.report) if result.report else None,
            "skipped": [{"what": w, "why": why} for w, why in result.skipped],
        }

    def family(self, key: str, *, fmt: str = "png") -> dict:
        """Render (or serve cached) a family, as asset references.

        Paths are returned relative to the cache root and resolved back through
        :meth:`asset`, so the client never sees or supplies a filesystem path.
        """
        files, was_cached = gallery(self.ctx, key, self.cache, fmt=fmt)
        items = []
        for path in files:
            rel = path.relative_to(self.cache.root)
            # The folder tree is how the pipeline groups these (by lag, by
            # comparison axis); keep it as the caption so a gallery of 109
            # small multiples is navigable rather than a wall of names.
            items.append({
                "asset": rel.as_posix(),
                "name": path.stem,
                "group": rel.parent.as_posix(),
            })
        return {"cached": was_cached, "count": len(items), "items": items}

    def asset(self, relative: str) -> Path:
        """Resolve a cache-relative path, refusing anything that escapes it."""
        root = self.cache.root.resolve()
        target = (root / relative).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise FileNotFoundError(relative)
        return target


class _Handler(BaseHTTPRequestHandler):
    service: ViewerService = None  # set by serve()
    server_version = "MEA-NAP-viewer"

    def log_message(self, *args) -> None:  # noqa: D102 - quieten stderr spam
        pass

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        try:
            if parsed.path == "/":
                self._send(200, "text/html; charset=utf-8", PAGE_HTML.encode())
            elif parsed.path == "/api/manifest":
                self._json(self.service.manifest())
            elif parsed.path == "/api/figure":
                self._figure(query)
            elif parsed.path == "/api/edgehistogram":
                self._json(self.service.edge_histogram(
                    _one(query, "rec"), int(_one(query, "lag")), _one(query, "name"),
                    overrides=parse_overrides(query, self.service.run_style()),
                    variant=query.get("variant", ["plain"])[0]))
            elif parsed.path == "/api/activity":
                self._activity(query)
            elif parsed.path == "/api/spikecheck":
                self._spike_check(query)
            elif parsed.path == "/api/edgecheck":
                self._edge_check(query)
            elif parsed.path == "/api/subnetwork":
                self._subnetwork(query)
            elif parsed.path == "/api/export":
                self._json(self.service.export())
            elif parsed.path == "/api/comparison":
                self._comparison(query)
            elif parsed.path == "/api/lagseries":
                self._lag_series(query)
            elif parsed.path == "/api/stats":
                self._stats(query)
            elif parsed.path == "/api/family":
                self._json(self.service.family(
                    _one(query, "key"), fmt=_fmt(query)))
            elif parsed.path == "/api/tracking":
                self._json(self.service.tracking())
            elif parsed.path == "/api/trackingpayload":
                self._json(self.service.tracking_payload(_one(query, "chain")))
            elif parsed.path == "/api/trackingoverview":
                self._json(self.service.tracking_overview())
            elif parsed.path == "/api/trackingdevelopment":
                # every parameter optional: none at all asks for the cell-days
                opt = {k: (query.get(k) or [None])[0] or None
                       for k in ("metric", "lag", "measure")}
                self._json(self.service.tracking_development(**opt))
            elif parsed.path == "/api/trackingnetwork":
                self._json(self.service.tracking_network(_one(query, "chain")))
            elif parsed.path == "/api/trackingpage":
                # the theme rides on the URL so the page can set it before
                # first paint, rather than flashing the wrong one
                self._send(200, "text/html; charset=utf-8",
                           self.service.tracking_page(_one(query, "chain")).encode())
            elif parsed.path == "/api/trace":
                self._trace(query)
            elif parsed.path == "/api/stim":
                self._stim(query)
            elif parsed.path == "/api/asset":
                self._file(self.service.asset(_one(query, "path")))
            else:
                self._json({"error": "not found"}, status=404)
        except FileNotFoundError as e:
            self._json({"error": f"not found: {e}"}, status=404)
        except ValueError as e:
            # Bad input from the page: report it verbatim, it is actionable.
            self._json({"error": str(e)}, status=400)
        except Exception as e:
            self._json({"error": f"{type(e).__name__}: {e}",
                        "traceback": traceback.format_exc()}, status=500)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        """The one write the viewer makes: a cell-type decision.

        Requiring a JSON content type is deliberate. Another site open in the
        same browser cannot send one to this loopback server without a CORS
        preflight, which is never answered, so only this page can write.
        """
        parsed = urlparse(self.path)
        try:
            if parsed.path != "/api/trackingoverride":
                self._json({"error": "not found"}, status=404)
                return
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() \
                    != "application/json":
                self._json({"error": "expected application/json"}, status=415)
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 10_000:
                raise ValueError("request body missing or too large")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("expected a JSON object")
            self._json(self.service.set_tracking_override(body))
        except FileNotFoundError as e:
            self._json({"error": f"not found: {e}"}, status=404)
        except (ValueError, json.JSONDecodeError) as e:
            self._json({"error": str(e)}, status=400)
        except Exception as e:
            self._json({"error": f"{type(e).__name__}: {e}",
                        "traceback": traceback.format_exc()}, status=500)

    # ── handlers ─────────────────────────────────────────────────────────────

    def _figure(self, query) -> None:
        fmt = _fmt(query)
        path = self.service.figure(
            _one(query, "rec"), int(_one(query, "lag")), _one(query, "name"),
            fmt=fmt, overrides=parse_overrides(query, self.service.run_style()),
            thumbnail=query.get("thumb", ["0"])[0] == "1",
            variant=query.get("variant", ["plain"])[0],
        )
        download = query.get("download", ["0"])[0] == "1"
        self._file(path, download_as=path.name if download else None)

    def _trace(self, query) -> None:
        """One packed calcium imaging peak-detection trace.

        A handler of its own rather than a line in ``do_GET``: served inline it
        was the only single-image route that never read ``download``, so its
        "Download PNG" opened the picture in a tab instead of saving it. There
        is still no ``fmt`` — a trace is a stored PNG, not a render — but the
        download contract is the same as every other figure's.
        """
        path = self.service.trace_figure(_one(query, "rec"), _one(query, "name"))
        download = query.get("download", ["0"])[0] == "1"
        self._file(path, download_as=path.name if download else None)

    def _stim(self, query) -> None:
        """One stimulation figure: PNG only, like a trace, since the packed
        fallback has no other form and the redrawn set is drawn as the run drew it."""
        path = self.service.stim_figure(_one(query, "rec"), _one(query, "name"))
        download = query.get("download", ["0"])[0] == "1"
        self._file(path, download_as=path.name if download else None)

    def _activity(self, query) -> None:
        fmt = _fmt(query)
        path = self.service.activity_figure(
            _one(query, "rec"), _one(query, "name"),
            fmt=fmt, overrides=parse_activity_overrides(query))
        download = query.get("download", ["0"])[0] == "1"
        self._file(path, download_as=path.name if download else None)

    def _spike_check(self, query) -> None:
        fmt = _fmt(query)
        path = self.service.spike_check_figure(
            _one(query, "rec"), _one(query, "name"), fmt=fmt)
        download = query.get("download", ["0"])[0] == "1"
        self._file(path, download_as=path.name if download else None)

    def _edge_check(self, query) -> None:
        fmt = _fmt(query)
        path = self.service.edge_check_figure(
            _one(query, "rec"), int(_one(query, "lag")), fmt=fmt)
        download = query.get("download", ["0"])[0] == "1"
        self._file(path, download_as=path.name if download else None)

    def _subnetwork(self, query) -> None:
        fmt = _fmt(query)
        path = self.service.subnetwork_figure(
            _one(query, "rec"), int(_one(query, "lag")), _one(query, "name"),
            fmt=fmt)
        download = query.get("download", ["0"])[0] == "1"
        self._file(path, download_as=path.name if download else None)

    def _comparison(self, query) -> None:
        fmt = _fmt(query)
        path = self.service.comparison(
            _one(query, "family"), _one(query, "level"), _one(query, "split"),
            _one(query, "metric"), lag=_optional_int(query, "lag"), fmt=fmt,
            thumbnail=query.get("thumb", ["0"])[0] == "1",
            overrides=parse_comparison_overrides(query),
        )
        download = query.get("download", ["0"])[0] == "1"
        self._file(path, download_as=path.name if download else None)

    def _stats(self, query) -> None:
        fmt = _fmt(query)
        path = self.service.stats_figure(
            _one(query, "lag"), _one(query, "key"), fmt=fmt,
            thumbnail=query.get("thumb", ["0"])[0] == "1",
            overrides=parse_comparison_overrides(query),
        )
        download = query.get("download", ["0"])[0] == "1"
        self._file(path, download_as=path.name if download else None)

    def _lag_series(self, query) -> None:
        fmt = _fmt(query)
        path = self.service.lag_series_figure(
            _one(query, "series"), _one(query, "key"), fmt=fmt,
            thumbnail=query.get("thumb", ["0"])[0] == "1",
            overrides=parse_comparison_overrides(query),
        )
        download = query.get("download", ["0"])[0] == "1"
        self._file(path, download_as=path.name if download else None)

    # ── plumbing ─────────────────────────────────────────────────────────────

    def _send(self, status: int, content_type: str, body: bytes,
              extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict, status: int = 200) -> None:
        self._send(status, "application/json", json.dumps(payload).encode())

    def _file(self, path: Path, download_as: str | None = None) -> None:
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        extra = ({"Content-Disposition": f'attachment; filename="{download_as}"'}
                 if download_as else {})
        self._send(200, ctype, path.read_bytes(), extra)


def _one(query: dict, key: str) -> str:
    value = query.get(key, [None])[0]
    if not value:
        raise ValueError(f"missing required parameter '{key}'")
    return value


def _optional_int(query: dict, key: str) -> int | None:
    """An optional whole-number parameter, absent or blank meaning "not given".

    ``int()``'s own message ("invalid literal for int() with base 10") reaches
    the page as the error text, so it is replaced with one naming the parameter.
    """
    value = query.get(key, [None])[0]
    if value is None or value == "":
        return None
    try:
        return int(value)
    except ValueError:
        raise ValueError(f"'{key}' must be a whole number, got {value!r}") from None


def _fmt(query: dict) -> str:
    fmt = query.get("fmt", ["png"])[0]
    if fmt not in ALLOWED_FORMATS:
        raise ValueError(f"unsupported format {fmt!r}; expected one of "
                         f"{list(ALLOWED_FORMATS)}")
    return fmt


#: Default port. Not 8765 — that is AnkiConnect's, and a collision there is
#: nastier than it sounds: ``HTTPServer`` sets ``SO_REUSEADDR``, so binding can
#: succeed while the browser reaches the *other* application. Hence
#: :func:`_port_in_use` below, which probes before binding rather than trusting
#: bind() to fail.
DEFAULT_PORT = 8912


def _port_in_use(host: str, port: int) -> bool:
    """Whether something is already answering on ``host:port``."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        return probe.connect_ex((host, port)) == 0


def serve(
    source: Path | str,
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    *,
    open_browser: bool = False,
    background: bool = False,
):
    """Serve *source* (a ``.meanap`` bundle or an output folder).

    Returns ``(httpd, service)``. With ``background=True`` the server runs on a
    daemon thread and the call returns immediately — how the tests drive it;
    otherwise it blocks until interrupted.

    ``host`` defaults to loopback deliberately. The bundle is unpublished data
    and there is no authentication here, so binding to a routable address would
    expose it to the network; do that only on a machine where that is intended.
    """
    if port and _port_in_use(host, port):
        raise OSError(
            f"Port {port} on {host} is already in use by another application, so "
            f"the viewer would be unreachable there (a browser would get that "
            f"application instead). Pass --port with a free port, or 0 to let the "
            f"system choose one."
        )

    service = ViewerService(source)
    handler = type("_BoundHandler", (_Handler,), {"service": service})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    url = f"http://{host}:{httpd.server_address[1]}/"

    if open_browser:
        import webbrowser
        webbrowser.open(url)

    if background:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return httpd, service

    print(f"MEA-NAP viewer: {url}   (Ctrl-C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping…")
    finally:
        httpd.shutdown()
        service.close()
    return httpd, service


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(
        prog="meanap-viewer",
        description="Browse a .meanap bundle (or an output folder) in a browser.")
    ap.add_argument("source", help="a .meanap bundle or an OutputData… folder")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT,
                    help="0 lets the system choose a free port")
    ap.add_argument("--no-browser", action="store_true",
                    help="don't open a browser window")
    args = ap.parse_args(argv)

    serve(args.source, args.host, args.port, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
