"""Top-level pipeline runner, orchestrating steps to mirror ``MEApipeline.m``."""

from __future__ import annotations

import datetime
import json
import math
import shutil
import time
from pathlib import Path
from typing import Callable

from meanap.params import (
    GENERATE_CSV_STEP, PARAMS_FILENAME, Params, default_cache_dir,
    default_derived_dir, is_remote_url, mode_for_params, save_params,
)
from meanap.pipeline.cancellation import CancelCheck, check_cancel
from meanap.pipeline.channel_layout import (
    CUSTOM_LAYOUT, FROM_FILE_LAYOUT, get_coords_from_layout, layout_label, layout_of,
    read_layout_file,
)
from meanap.pipeline.io import (
    RAW_EXTENSIONS,
    load_raw_recording,
    raw_electrode_table,
    save_spike_times_npz,
)
from meanap.pipeline.step2 import _run_step2_neuronal_activity
from meanap.pipeline.step3 import _run_step3_functional_connectivity
from meanap.pipeline.step4 import _run_step4_network_metrics
from meanap.pipeline.output_folders import (
    create_output_folders, next_free_output_name, output_name_taken,
)
from meanap.pipeline.progress import (
    ProgressFn, RunProgress, plan_catnap, plan_ephys,
)
from meanap.pipeline.resume import (
    already_done, build_input_locator, missing_step_inputs,
)
from meanap.pipeline.spike_detection import SpikeDetectionParams, detect_spikes_recording
from meanap.pipeline.spreadsheet import (
    RecordingInfo, generate_spreadsheet, read_recording_csv,
)
from meanap.pipeline.verbosity import RunLog, as_run_log
from meanap.remote.source import stream_needing_work


def default_output_folder_name() -> str:
    """Default output folder name, matching MATLAB's ``'OutputData' + ddmmmyyyy``."""
    return "OutputData" + datetime.date.today().strftime("%d%b%Y")


def continues_in_place(params: Params) -> bool:
    """Whether this run is picking up an interrupted one in the same folder."""
    return bool(params.continue_interrupted)


def resumes_in_place(params: Params) -> bool:
    """Whether this run *means* to write into an existing output folder.

    Starting mid-pipeline with nothing else configured to read from is the
    "continue where I left off" case: the earlier steps' output is in that
    folder, and the run is going to read it. Renaming there would strand the
    inputs — so the collision check has to know the difference between
    re-entering a run and landing on top of an unrelated one.
    """
    return (
        params.start_analysis_step > 1
        and not params.prior_analysis
        and not params.spike_detected_data
        and bool(params.output_data_folder_name)
    )


def resolve_output_folder_name(
    params: Params, log: Callable[[str], None] = print,
) -> str:
    """The folder name this run writes to, avoiding an existing run's.

    Both the folder and the ``.meanap`` beside it are checked — see
    :func:`~meanap.pipeline.output_folders.output_name_taken`. Set
    ``Params.overwrite_existing_output`` to land on it deliberately.
    """
    name = params.output_data_folder_name or default_output_folder_name()
    parent = Path(params.output_data_folder or ".")

    if params.continue_interrupted:
        # The folder is the point: continuing means filling the gaps in the run
        # that stopped, not starting a neighbour to it.
        if output_name_taken(parent, name):
            log(f"Continuing the interrupted run in {parent / name} — "
                f"recordings already finished will be skipped.")
        else:
            log(f"Nothing to continue in {parent / name}; running from the start.")
        return name

    if resumes_in_place(params) or params.overwrite_existing_output:
        if params.overwrite_existing_output and output_name_taken(parent, name):
            log(f"Overwriting the existing run in {parent / name} (as configured).")
        return name

    if not output_name_taken(parent, name):
        return name

    fresh = next_free_output_name(parent, name)
    log(f"'{name}' already holds a run — writing to '{fresh}' instead so it is "
        f"not overwritten.")
    log(f"  To replace the earlier run instead, delete it or set "
        f"Params.overwrite_existing_output = True.")
    return fresh


def run_pipeline(
    params: Params,
    log: Callable[[str], None] = print,
    should_cancel: CancelCheck = None,
    progress: "ProgressFn | None" = None,
) -> Path:
    """Run the pipeline steps in ``[start_analysis_step, stop_analysis_step]``.

    Creates the same output folder tree as the MATLAB pipeline
    (``CreateOutputFolders.m``) up front, then runs each requested step.
    Steps 1-4 are all implemented (see ``python/PIPELINE_PORT_STATUS.md`` for
    which parts of each step have exact MATLAB parity vs. are deterministic
    approximations / not yet ported).

    ``should_cancel``, if given, is polled at step boundaries and once per
    recording inside each step; when it returns ``True`` the run unwinds by
    raising :class:`~meanap.pipeline.cancellation.PipelineCancelled`. Callers
    that offer a Stop button should catch that and treat it as a clean stop.

    ``log`` is promoted to a :class:`~meanap.pipeline.verbosity.RunLog` at
    ``params.verbose_level`` and handed to every step, so a Verbose or Debug
    run says more through the same callable — see ``pipeline/verbosity.py``.

    ``progress``, if given, receives a :class:`~meanap.pipeline.progress.Progress`
    snapshot as each recording finishes — a completed fraction and a calibrated
    estimate of the time left. It is called from whichever thread the pipeline
    runs on, so a UI must marshal it (a Qt signal already does).

    When ``params.start_analysis_step > 1`` the inputs the starting step needs
    are resolved through :mod:`meanap.pipeline.resume` — this run's output
    folder first, then ``prior_analysis_path``/``spike_detected_data`` — and
    validated before any compute starts.
    """
    # Everything below — every step, every worker that is handed this — logs
    # through the level the run was configured with. See pipeline/verbosity.py.
    log = as_run_log(log, params.verbose_level)

    if not params.spreadsheet_file_name:
        raise ValueError("Spreadsheet file must be set")
    if not params.output_data_folder:
        raise ValueError("Output data folder must be set")
    # FromFile reads the electrode table an import, or step 1 on a MaxWell
    # recording, writes into each spike file; the in-pipeline sorter writes
    # none, so that run would get as far as step 2 before finding out.
    if params.channel_layout == FROM_FILE_LAYOUT and params.spike_source == "sort":
        raise ValueError(
            f"Channel layout {FROM_FILE_LAYOUT!r} is for imported spike-sorted data "
            "and for spikes detected on MaxWell recordings, not for the "
            "in-pipeline sorter. Pick the array's layout for this run.")
    # A Custom layout is its table; a params file written by hand may name
    # only the file it is in. Read it now, so every step has the table.
    if params.channel_layout == CUSTOM_LAYOUT:
        if not params.custom_layout and params.custom_layout_file:
            params.custom_layout = read_layout_file(params.custom_layout_file)
        if not params.custom_layout:
            raise ValueError(
                "Channel layout is Custom but no layout file was given: set "
                "custom_layout_file to a CSV of channel, x, y (in µm).")
        log(f"Electrode layout: {layout_label(layout_of(params))}"
            + (f", from {params.custom_layout_file}" if params.custom_layout_file else ""))

    # Optional step, before anything reads the sheet: build it from the raw
    # data folder. Ported from MEApipeline.m's ``generateCSV`` block, except
    # that this one keeps whatever DIVs and genotypes the sheet already had.
    if GENERATE_CSV_STEP in params.optional_steps_to_run:
        generate_spreadsheet(params.raw_data, params.spreadsheet_file_name, log)

    recordings = read_recording_csv(params.spreadsheet_file_name, params.spreadsheet_range)
    if not recordings:
        raise ValueError("No recordings found in the given spreadsheet range")
    _check_from_file_layout(params, recordings)
    group_names = sorted({r.group for r in recordings})

    from meanap.pipeline.step_times import for_this_computer

    # A continued run redoes only what was missing, so its step times say
    # nothing about how long a recording takes; it neither learns nor teaches.
    reporter = RunProgress(
        progress, express=params.express_mode,
        times=None if params.continue_interrupted else for_this_computer())
    reporter.plan(
        plan_catnap(n_recordings=len(recordings)) if params.suite2p_mode
        else plan_ephys(
            start_step=params.start_analysis_step,
            stop_step=params.stop_analysis_step,
            n_recordings=len(recordings),
            stimulation=params.stimulation_mode,
        )
    )

    folder_name = resolve_output_folder_name(params, log)
    output_root = create_output_folders(
        Path(params.output_data_folder), folder_name, group_names,
        include_not_box_plots=params.include_not_box_plots,
    )
    from meanap.version import pipeline_label

    # First line of every run log, so a log pasted into an issue says which
    # pipeline and version produced it without anyone having to ask.
    log(pipeline_label(mode_for_params(params)))
    log(f"Output folder ready: {output_root}")
    # Before anything asks what is already finished: an express run left its
    # results in the bundle beside this folder, not in it.
    # Re-running later steps in place reads the earlier steps' files from this
    # folder, so it needs them back out of the bundle just the same.
    if params.continue_interrupted or resumes_in_place(params) or (
            params.start_analysis_step > 1 and params.overwrite_existing_output):
        _restore_bundle_for_continue(output_root, log)
    _log_run_header(params, recordings, output_root, log)

    # Snapshot the settings alongside the results. Until this, an output folder
    # recorded nothing about how it was produced — and every plotting routine
    # reads Params, so reconstructing a figure later needs it.
    try:
        save_params(params, output_root)
    except Exception as e:
        log(f"Warning: could not write {PARAMS_FILENAME}: {e}")

    # A continued run may be continuing a *different* spreadsheet — a recording
    # added, or one taken out. The numbers follow the spreadsheet on their own;
    # the per-recording figures do not, so they are reconciled here.
    if params.continue_interrupted:
        _reconcile_roster(params, output_root, recordings, log)

    # Raises on a misconfigured prior-analysis/spike-data path, before any work.
    locator = build_input_locator(params, output_root)
    if locator.is_resuming:
        for line in locator.describe():
            log(line)

    if params.random_seed is None:
        log("Random seed: not set — stochastic steps (3, 4) will differ between runs.")
    else:
        log(f"Random seed: {params.random_seed} — stochastic steps are reproducible.")

    # A remote source is checked before any transfer: listing is free, and a
    # batch that silently shrinks is the failure worth spending seconds to avoid.
    if is_remote_url(params.raw_data):
        _check_remote_source(params, recordings, log, reporter)

    # CAT-NAP (suite2p calcium imaging) path. In MATLAB, Params.suite2pMode == 1
    # replaces spike detection + connectivity (steps 1 & 3) with suite2pToAdjm,
    # swaps step-2 stats for calTwopActivityStats, and feeds the shared step-4
    # network metrics. We run that whole flow here instead of the ephys steps —
    # the raw MEA .mat files those steps expect don't exist for calcium imaging data.
    if params.suite2p_mode:
        log("\n=== CAT-NAP (suite2p) pipeline ===")
        from meanap.catnap.pipeline import RESUME_STEP, run_catnap_pipeline

        # CAT-NAP has no step 1 or 3 — adjacency is built in step 2, as in
        # MATLAB — so step 4 is the only boundary the step range can act on.
        # Say so rather than silently ignoring a setting the Run tab
        # happily lets the user change.
        if 1 < params.start_analysis_step < RESUME_STEP:
            log(f"  Note: starting at step {params.start_analysis_step} is the same as "
                "starting at step 1 in CAT-NAP mode — only step 4 can be resumed.")
        if params.stop_analysis_step < RESUME_STEP:
            log(f"  Note: stopping at step {params.stop_analysis_step} has no effect in "
                "CAT-NAP mode — the calcium path runs as one step.")
        if params.start_analysis_step >= RESUME_STEP:
            _check_catnap_resume_inputs(locator, recordings, params, log)

        run_catnap_pipeline(
            params, recordings, output_root, log, should_cancel, locator=locator,
            progress=reporter,
        )
        if params.express_mode:
            # Claimed from what is on disk, not from the setting that asked for
            # it: a recording can be skipped, or have nothing to draw, and a
            # manifest promising figures the bundle does not carry is worse
            # than one that says nothing (see bundle.RECONSTRUCTABLE_FAMILIES).
            from meanap.pipeline.render import TRACE_DIR

            drew_traces = any((output_root / TRACE_DIR).rglob("*.png"))
            bundle = _write_run_bundle(
                params, recordings, output_root, log, mode="catnap",
                embedded_figures=["2p_traces"] if drew_traces else [])
            output_root = _discard_folder_for_bundle(output_root, bundle, log)
        _report_working_dirs(params, log)
        reporter.finish()
        return output_root

    start = params.start_analysis_step
    stop = params.stop_analysis_step
    if start > stop:
        raise ValueError(
            f"Start step ({start}) is after stop step ({stop}) — nothing to run."
        )

    # Fail fast when resuming with nothing to resume from. Without this a bad
    # path just makes every recording log "SKIP: spike data not found" and the
    # run "succeeds" with empty CSVs.
    if start > 1:
        missing = missing_step_inputs(locator, recordings, start)
        if len(missing) == len(recordings):
            detail = "; ".join(f"{name}: {', '.join(gaps)}" for name, gaps in missing.items())
            hint = (
                "Enable 'Use prior analysis' and set the previous analysis folder"
                if not locator.is_resuming
                else "Check that the previous analysis folder holds these recordings"
            )
            raise ValueError(
                f"Cannot start at step {start}: no recording has the inputs it needs "
                f"({detail}). {hint}, or start at step 1."
            )
        for name, gaps in missing.items():
            log(f"  ! {name} will be skipped — missing {', '.join(gaps)}")

    # Port of MEApipeline.m's Params.timeProcesses: tic/toc around each step,
    # gated by the same flag, printed in the same "Step N duration (seconds):
    # X" format at the end of the run. Additionally (MATLAB has no equivalent
    # of this) tracks a total across whichever steps actually ran, and — since
    # this port has no single chained .mat file to eyeball afterward — writes
    # a small step_durations.json into the output folder so timings can be
    # read back programmatically (e.g. for a MATLAB-vs-Python speed
    # comparison) instead of scraped from the log.
    step_durations: dict[int, float] = {}
    pipeline_start = time.perf_counter() if params.time_processes else None

    def _run_timed_step(step_num: int, fn: Callable[[], None]) -> None:
        if not params.time_processes:
            fn()
            return
        t0 = time.perf_counter()
        fn()
        step_durations[step_num] = time.perf_counter() - t0

    if start <= 1 <= stop:
        check_cancel(should_cancel)
        _run_timed_step(1, lambda: _run_step1_spike_detection(
            params, recordings, output_root, log, should_cancel, reporter,
        ))
    else:
        log("Skipping step 1 (spike detection) — outside the selected step range.")

    # Stimulation analysis (MEA-Stim) — runs right after spike detection when
    # enabled, mirroring MATLAB's MEApipeline: batchDetectStim +
    # batchProcessSpikesFromStim run at the end of step 1 and stimActivityAnalysis
    # + saveEphysStatsStim at the end of step 2 — never after step 4. This port's
    # combined step consumes step-1 spike times + the raw voltage and has no
    # dependency on steps 2-4, so it runs here (before the network steps). It
    # self-skips any recording whose step-1 spikes aren't on disk yet.
    if params.stimulation_mode:
        check_cancel(should_cancel)
        from meanap.pipeline.stim_step import run_stim_analysis
        _run_timed_step(5, lambda: run_stim_analysis(
            params, recordings, output_root, log, should_cancel, reporter,
        ))

    if start <= 2 <= stop:
        check_cancel(should_cancel)
        _run_timed_step(2, lambda: _run_step2_neuronal_activity(
            params, recordings, output_root, log, should_cancel, reporter,
        ))
    else:
        log("Skipping step 2 (neuronal activity) — outside the selected step range.")

    if start <= 3 <= stop:
        check_cancel(should_cancel)
        _run_timed_step(3, lambda: _run_step3_functional_connectivity(
            params, recordings, output_root, log, should_cancel, reporter,
        ))
    else:
        log("Skipping step 3 (functional connectivity) — outside the selected step range.")

    if start <= 4 <= stop:
        check_cancel(should_cancel)
        _run_timed_step(4, lambda: _run_step4_network_metrics(
            params, recordings, output_root, log, should_cancel, reporter,
        ))
    else:
        log("Skipping step 4 (network activity) — outside the selected step range.")

    written_bundle = None
    if params.express_mode:
        # Nothing here needs embedding any more: the spike-detection checks
        # used to travel as images because they are drawn from raw voltage, but
        # they now travel as the slices they actually show (plotting.py).
        written_bundle = _write_run_bundle(
            params, recordings, output_root, log, mode="ephys")

    if params.time_processes:
        total_duration = time.perf_counter() - pipeline_start
        for step_num in (1, 2, 3, 4, 5):
            if step_num in step_durations:
                label = "Stim analysis" if step_num == 5 else f"Step {step_num}"
                log(f"{label} duration (seconds): {step_durations[step_num]:.1f}")
        log(f"Total pipeline duration (seconds): {total_duration:.1f}")
        try:
            with open(output_root / "step_durations.json", "w") as fh:
                json.dump(
                    {
                        **{f"step{n}": d for n, d in step_durations.items()},
                        "total": total_duration,
                    },
                    fh, indent=2,
                )
        except Exception as e:
            log(f"Warning: could not save step_durations.json: {e}")

    if params.express_mode:
        # Last, so the timing block above still has a folder to write into.
        output_root = _discard_folder_for_bundle(output_root, written_bundle, log)

    _report_working_dirs(params, log)
    reporter.finish()
    return output_root


def _describe_spikes(result, duration_s: float) -> list[str]:
    """What step 1 actually found, per detection method.

    A count and a mean rate per method is the check anyone does by hand after
    a detection run — a method that found nothing, or found a million spikes
    on one noisy channel, shows up here rather than three steps later in a
    network metric that looks odd.
    """
    import numpy as np

    per_method: dict[str, list[int]] = {}
    for by_method in result.spike_times.values():
        for method, times in by_method.items():
            per_method.setdefault(method, []).append(len(times))

    lines = []
    for method, counts in per_method.items():
        arr = np.asarray(counts, dtype=float)
        total = int(arr.sum())
        active = int((arr > 0).sum())
        rate = total / duration_s / max(len(arr), 1) if duration_s else float("nan")
        lines.append(f"      {method}: {total} spikes on {active}/{len(arr)} "
                     f"channels, {rate:.2f} Hz mean firing rate")
    return lines


def _log_run_header(
    params: Params,
    recordings: list[RecordingInfo],
    output_root: Path,
    log: RunLog,
) -> None:
    """What this run is, above and beyond the folder it writes to.

    Only reached at Verbose and above. A Normal run's log says what the
    pipeline is *doing*; this says what it was *asked* to do — which batch,
    which settings differ from the defaults, and (at Debug) on what machine
    with which libraries. That is the part a log has to carry for a result to
    be reproducible from it months later.
    """
    if not log.wants_detail:
        return

    log.detail(f"  Log level: {log.level}")
    log.detail_lines(_describe_batch(params, recordings))
    log.detail_lines(_describe_run_shape(params))
    log.detail_lines(_describe_settings(params, log.wants_debug))
    log.debug_lines(_describe_environment(params, output_root))


def _describe_batch(params: Params, recordings: list[RecordingInfo]) -> list[str]:
    """The recordings this run covers, grouped the way the analysis will be."""
    def divs_of(recs: list[RecordingInfo]) -> str:
        seen = sorted({r.div for r in recs if r.div is not None})
        if not seen:
            return ""
        # DIV is a float in the spreadsheet but almost always whole.
        shown = [f"{d:g}" for d in seen]
        return f"  DIV {', '.join(shown)}"

    groups: dict[str, list[RecordingInfo]] = {}
    for rec in recordings:
        groups.setdefault(rec.group, []).append(rec)

    lines = [f"  Batch: {len(recordings)} recording(s), {len(groups)} group(s)"
             f"{divs_of(recordings)}"]
    for name, recs in groups.items():
        lines.append(f"    {name}: {len(recs)} recording(s){divs_of(recs)}")
    lines.append(f"  Spreadsheet: {params.spreadsheet_file_name} "
                 f"(rows {params.spreadsheet_range})")
    return lines


def _describe_run_shape(params: Params) -> list[str]:
    """The handful of settings that decide what the run computes at all."""
    if params.suite2p_mode:
        shape = "CAT-NAP: calcium imaging, adjacency built in step 2"
    else:
        shape = (f"Steps {params.start_analysis_step}-{params.stop_analysis_step}"
                 f", spike method {params.spikes_method}")
    lags = ", ".join(str(v) for v in params.func_con_lag_val)
    lines = [f"  {shape}; lags {lags} ms"]
    if params.optional_steps_to_run:
        lines.append(f"  Optional steps: {', '.join(params.optional_steps_to_run)}")
    return lines


def _describe_settings(params: Params, everything: bool) -> list[str]:
    """The settings, as ``params_summary`` groups them for the report.

    Verbose lists what differs from the defaults — the answer to "what was
    different about this run?", and usually a dozen lines. Debug appends every
    field to that, because at that point the question is "what exactly did it
    use?" — appends rather than replaces, so a Debug log still contains, line
    for line, everything a Verbose one would have said.
    """
    from meanap.params_summary import summarise_params

    try:
        summary = summarise_params(params)
    except Exception as e:                       # never lose a run over a log line
        return [f"  (could not summarise the settings: {e})"]

    changed = [e for g in summary.groups for e in g.entries if e.changed]
    if changed:
        lines = [f"  Settings changed from the defaults ({len(changed)}):"]
        lines += [f"    {e.name} = {e.value!r}   (default {e.default!r})"
                  for e in changed]
    else:
        lines = ["  Settings: every field is at its default."]

    if everything:
        lines.append(f"  All {summary.total} settings, grouped as Params "
                     f"declares them (* = changed):")
        for group in summary.groups:
            if not group.entries:
                continue
            lines.append(f"    {group.name}")
            for entry in group.entries:
                mark = "*" if entry.changed else " "
                lines.append(f"     {mark} {entry.name} = {entry.value!r}")
    return lines


def _describe_environment(params: Params, output_root: Path) -> list[str]:
    """Machine, interpreter and library versions — the Debug-only preamble.

    Numbers that differ between two runs of the same settings are usually
    explained here rather than in the pipeline, so a Debug log is worth little
    without it.
    """
    import os
    import platform
    import sys

    lines = [
        f"  Python {sys.version.split()[0]} on {platform.platform()}",
        f"  Machine: {os.cpu_count() or '?'} CPU(s); "
        f"recording workers {params.recording_workers or 'auto'}, "
        f"spike-detection channel workers "
        f"{params.spike_detection_channel_workers or 'auto'}",
        f"  Output root: {output_root.resolve()}",
    ]
    versions = []
    for name in ("numpy", "scipy", "pandas", "matplotlib", "numba"):
        try:
            versions.append(f"{name} {__import__(name).__version__}")
        except Exception:
            versions.append(f"{name} —")
    lines.append(f"  Libraries: {', '.join(versions)}")
    return lines


def _check_from_file_layout(params: Params, recordings) -> None:
    """Refuse FromFile up front for raw files that record no positions.

    Step 1 writes an electrode table only for a format that has one (MaxWell);
    on anything else FromFile would fail in step 2, after all of step 1. Only
    local files are looked at — a remote one is checked when step 1 reads it.
    """
    if (params.channel_layout != FROM_FILE_LAYOUT or params.spike_source != "detect"
            or params.start_analysis_step > 1 or not params.raw_data
            or is_remote_url(params.raw_data)):
        return
    from meanap.pipeline.io import find_raw_file
    from meanap.pipeline.maxwell import is_maxwell_h5

    no_positions = []
    for rec in recordings:
        raw = find_raw_file(params.raw_data, rec.filename)
        if raw is not None and not is_maxwell_h5(raw.path):
            no_positions.append(raw.path.name)
    if no_positions:
        raise ValueError(
            f"Channel layout {FROM_FILE_LAYOUT!r} takes electrode positions from "
            "each recording's own file, which only MaxWell recordings (and "
            "spike-sorted imports) have. These files have none: "
            f"{', '.join(no_positions[:5])}" + (" …" if len(no_positions) > 5 else "")
            + ". Pick the array's layout for this run.")


def _build_raw_source(params: Params, log):
    """The source step 1 reads recordings from — local folder or remote store."""
    from meanap.params import default_cache_dir
    from meanap.remote import open_store
    from meanap.remote.cache import FileCache, resolve_budget
    from meanap.remote.source import RecordingSource

    store = open_store(params)
    if not store.copies:
        return RecordingSource(store=store, cache=None, log=log)

    cache_dir = default_cache_dir(params)
    budget = resolve_budget(cache_dir, params.cache_budget_gb)
    log(f"Remote data: {store}")
    log(f"  cache {cache_dir}  ({budget / 1e9:.1f} GB budget, "
        f"prefetch depth {params.prefetch_depth})")
    return RecordingSource(
        store=store, cache=FileCache(root=cache_dir, budget_bytes=budget), log=log)


def _check_remote_source(params: Params, recordings, log, progress=None) -> None:
    """Pre-flight a remote source before any transfer starts.

    Listing costs nothing, so there is no reason to discover a missing
    recording after an hour of downloading — and every reason not to: a batch
    that quietly analyses a fraction of what was asked for still produces
    group comparisons and cartography boundaries, computed from the fraction.
    """
    from meanap.remote import open_store, run_preflight

    store = open_store(params)
    names = [r.filename for r in recordings]
    from meanap.params import default_derived_dir

    report = run_preflight(
        store, names,
        mode="catnap" if params.suite2p_mode else "ephys",
        spreadsheet=params.spreadsheet_file_name or None,
        cache_dir=default_cache_dir(params),
        cache_budget_gb=params.cache_budget_gb,
        prefetch_depth=params.prefetch_depth,
        # Resolved the same way the source will resolve it, so the estimate and
        # the transfer agree about what an earlier run already left behind.
        derived_root=default_derived_dir(params, store.copies) or None,
    )
    log("\n=== Pre-flight ===")
    for line in report.render().splitlines():
        log(line)
    # Listing already established exactly how much will be transferred, so the
    # download figure is exact from the first byte rather than growing as files
    # are discovered.
    if progress is not None and report.fetch_bytes:
        progress.expect_transfer(report.fetch_bytes)
    if not report.ok:
        raise ValueError(
            "The remote source is not ready to run (see the pre-flight report "
            "above). Fix the problems listed, or run meanap-preflight with "
            "--write-spreadsheet to correct recording names.")


def _reconcile_roster(params: Params, output_root: Path, recordings, log) -> None:
    """Report — and optionally remove — work for recordings no longer listed."""
    from meanap.pipeline.roster import (
        find_stale_recordings, prune_recordings, report_stale,
    )

    stale = find_stale_recordings(output_root, {r.filename for r in recordings})
    if not stale:
        return
    pruned = False
    if params.prune_removed_recordings:
        pruned = prune_recordings(stale, log=log) > 0
    report_stale(stale, pruned=pruned, log=log)


def _human_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"


def _dir_bytes(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def _sweep_empty_dirs(root: Path) -> int:
    """Remove directories under *root* that hold no files, deepest first.

    The remote cache evicts each recording's files as soon as its analysis is
    done, which is what keeps peak storage bounded — but eviction removes
    files, not the directories that held them. Over several runs (and several
    share links, each with its own subtree) a cache that is genuinely empty
    still looks like megabytes of structure, which is alarming in exactly the
    way express mode is meant to avoid. Returns how many were removed.
    """
    removed = 0
    for path in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if not path.is_dir():
            continue
        try:
            next(path.iterdir())
        except StopIteration:
            try:
                path.rmdir()
                removed += 1
            except OSError:
                pass
        except OSError:
            pass
    return removed


def _report_working_dirs(params: Params, log) -> None:
    """Say what a remote run left behind besides its result.

    Express mode's claim is that the bundle is the whole run, and for the
    *output folder* that is true. It was never true of the two directories a
    remote run needs — the streamed-file cache and the derived denoising
    outputs — and the second of those is routinely much larger than the bundle
    (5.7 GB against 182 MB on a 378-recording batch). Leaving that undisclosed
    is what makes it feel like a leak rather than a cache.

    Also sweeps the cache's empty skeleton, since eviction leaves directories
    behind and a swept cache reads as "nothing here" instead of "megabytes".
    """
    if not is_remote_url(params.raw_data):
        return

    cache = default_cache_dir(params)
    if cache.is_dir():
        size = _dir_bytes(cache)
        swept = _sweep_empty_dirs(cache)
        if size:
            log(f"Cache: {_human_bytes(size)} still in {cache} "
                "(re-fetchable; safe to delete).")
        elif swept:
            log(f"Cache: emptied, and {swept} leftover folder(s) removed from {cache}.")

    derived = default_derived_dir(params, remote=True)
    dpath = Path(derived) if derived else None
    if dpath is not None and dpath.is_dir():
        size = _dir_bytes(dpath)
        if size:
            n = sum(1 for c in dpath.iterdir() if c.is_dir())
            log(f"Derived data: {_human_bytes(size)} across {n} recording(s) in {dpath}")
            log("  Kept on purpose — it is the denoising output, so a re-run skips "
                "denoising entirely. Deleting it only costs that work.")


def _map_positions(params, channels, electrodes):
    """Plot positions of *channels* for the signal-quality map, or ``None``.

    From the file where it records them (MaxWell), else from the channel
    layout; a layout that cannot place them just means no map.
    """
    import numpy as np

    if electrodes is not None and "coords" in electrodes:
        return np.asarray(electrodes["coords"], dtype=float)
    try:
        from meanap.pipeline.probes import layout_coords_for_channels

        coords, known = layout_coords_for_channels(params.channel_layout, channels)
    except Exception:  # noqa: BLE001 — no map, nothing else lost
        return None
    return coords if known.any() else None


def _restore_bundle_for_continue(output_root: Path, log) -> None:
    """Unpack an express run's bundle so this run can skip what it finished.

    Express mode and continuing are each other's blind spot. Express keeps the
    ``.meanap`` and removes the folder because the bundle holds everything the
    folder did; continuing decides what to skip by looking for each recording's
    artefact *in the folder*. Run one after the other, the announcement that
    finished recordings will be skipped came out — ``output_name_taken`` counts
    the bundle as the run existing — and then nothing was skipped, because the
    files it looks for went with the folder.

    So they are made to compose: the data comes back out of the bundle, and
    every existing skip decision then works unchanged. Only data is restored,
    never figures, and only files this folder does not already have — see
    :func:`~meanap.pipeline.export.unpack_bundle_data`.

    Guarded: a bundle that will not open costs the *saving*, not the run. It is
    said out loud, because the line above it has already promised a skip.
    """
    from meanap.pipeline.bundle import BUNDLE_SUFFIX
    from meanap.pipeline.export import unpack_bundle_data

    bundle = output_root.with_suffix(BUNDLE_SUFFIX)
    if not bundle.is_file():
        return

    log(f"Continuing from {bundle.name} — express mode kept the bundle in "
        f"place of the folder.")
    try:
        unpack_bundle_data(bundle, output_root, log=lambda m: log(f"  {m}"))
    except Exception as e:                            # noqa: BLE001
        log(f"  Could not read it ({e}) — running from the start instead.")


def _discard_folder_for_bundle(output_root: Path, bundle: Path | None, log) -> Path:
    """Drop the run folder now the bundle holds everything it did.

    Express mode's whole claim is that the ``.meanap`` is sufficient — every
    figure in the folder is redrawable from it, and every data file is inside
    it. Keeping both is keeping two copies of the same run, the larger of which
    is the one the user was trying not to produce.

    The folder is removed only after the bundle has been *opened and read back*.
    "The file exists" is not the same as "the file is good", and this deletes
    results: a truncated zip must cost the export, not the run.

    Returns what the run should report as its output — the bundle when the
    folder went, the folder when it stayed.
    """
    from meanap.pipeline.bundle import open_bundle

    if bundle is None or not bundle.is_file():
        log("Keeping the output folder: no bundle was written.")
        return output_root
    try:
        with open_bundle(bundle) as opened:
            if not opened.manifest.get("recordings"):
                raise ValueError("it names no recordings")
    except Exception as e:                            # noqa: BLE001
        log(f"Keeping the output folder: the bundle did not read back ({e}).")
        return output_root

    try:
        shutil.rmtree(output_root)
    except OSError as e:
        log(f"Keeping the output folder: it could not be removed ({e}).")
        return output_root

    log(f"Removed {output_root.name}/ — the bundle holds all of it.")
    log("  Need the folder back (to share with someone without MEA-NAP)? "
        "Open the bundle in the viewer and press 'Export output folder'.")
    return bundle


def _write_run_bundle(
    params: Params, recordings, output_root: Path, log, *, mode: str,
    embedded_figures: list[str] | None = None,
) -> Path | None:
    """Pack an express run into one shareable ``.meanap`` file.

    Guarded: the output folder is already complete and usable by this point, so
    a packing failure costs the run nothing but the convenience file.
    """
    from meanap.pipeline.bundle import build_manifest, write_bundle

    try:
        manifest = build_manifest(params, recordings, mode=mode,
                                  embedded_figures=embedded_figures)
        path = write_bundle(output_root, manifest)
        size_mb = path.stat().st_size / 1e6
        log(f"\nBundle written: {path}  ({size_mb:.1f} MB)")
        log("  Open it in viewer mode, or pass it as the prior analysis folder "
            "to re-run from it.")
        return path
    except Exception as e:
        log(f"Warning: could not write the run bundle: {e}")
        return None


def _check_catnap_resume_inputs(locator, recordings, params: Params, log) -> None:
    """Fail fast when a CAT-NAP step-4 resume has nothing to resume from.

    Same reasoning as the ephys check in :func:`run_pipeline`: without it a
    mis-set path just logs "SKIP" for every recording and the run "succeeds"
    with empty CSVs.
    """
    missing = missing_step_inputs(
        locator, recordings, params.start_analysis_step, suite2p_mode=True)
    if len(missing) == len(recordings):
        detail = "; ".join(f"{name}: {', '.join(gaps)}" for name, gaps in missing.items())
        hint = (
            "Enable 'Use prior analysis' and set the previous analysis folder"
            if not locator.is_resuming
            else "Check that the previous analysis folder holds these recordings"
        )
        raise ValueError(
            f"Cannot start at step {params.start_analysis_step}: no recording has the "
            f"inputs it needs ({detail}). {hint}, or start at step 1."
        )
    for name, gaps in missing.items():
        log(f"  ! {name} will be skipped — missing {', '.join(gaps)}")


#: How far through one recording's step 1 each stage gets it. Loading a large
#: file is a real share; detection is most of it; the checks summary the rest.
STEP1_LOADED = 0.15
STEP1_DETECTED = 0.90
#: Report detection progress about this many times per recording, whatever the
#: channel count — a 1000-channel array would otherwise send 1000 updates.
CHANNEL_REPORTS = 40


def _channel_progress(progress: RunProgress, recording: str):
    """A ``(done, total)`` channel callback that moves *progress* through detection."""
    def report(done: int, total: int) -> None:
        if total <= 0:
            return
        every = max(1, total // CHANNEL_REPORTS)
        if done % every and done != total:
            return
        share = STEP1_LOADED + (STEP1_DETECTED - STEP1_LOADED) * done / total
        progress.item_progress(share, f"{recording} · detecting spikes, "
                                      f"{done} of {total} channels")
    return report


def _absolute_thresholds(params: Params) -> tuple[list[float], float]:
    """``(µV below zero, µV per unit of the traces)`` for step 1's absolute thresholds.

    Checked before any recording is loaded, so a threshold of zero or a unit
    the detector cannot convert stops the run rather than being found out
    after an hour of detection.
    """
    from meanap.pipeline.spike_detection import UV_PER_UNIT

    values = [abs(float(v)) for v in params.abs_thresholds]
    if any(v == 0 or not math.isfinite(v) for v in values):
        raise ValueError(f"Absolute thresholds must be non-zero numbers of µV; got "
                         f"{params.abs_thresholds}")
    unit = params.potential_difference_unit
    if values and unit not in UV_PER_UNIT:
        raise ValueError(f"Absolute thresholds are in µV, but the potential difference "
                         f"unit '{unit}' is not one of {', '.join(UV_PER_UNIT)}")
    return list(dict.fromkeys(values)), UV_PER_UNIT.get(unit, 1.0)


def _absolute_threshold_warnings(result, abs_thresholds_uv: list[float], params: Params,
                                 duration_s: float) -> list[str]:
    """What an absolute threshold's results say about its units, if anything.

    The threshold is µV converted by **Potential difference unit**, so a unit
    that does not match the recording puts the line a million times too far
    off: no spike anywhere, or every sample a spike. Either is said, since
    neither looks like an error otherwise.
    """
    from meanap.pipeline.spike_detection import absolute_threshold_method_name

    warnings = []
    unit = params.potential_difference_unit
    channels = result.spike_times.values()
    # A spike at every refractory period, give or take alignment.
    ceiling = 0.5 * duration_s / max(params.ref_period * 1e-3, 1.0 / result.fs)
    for uv in abs_thresholds_uv:
        method = absolute_threshold_method_name(uv)
        counts = [len(ch.get(method, ())) for ch in channels if method in ch]
        if not counts:
            continue
        if max(counts) == 0:
            warnings.append(
                f"{method}: no spikes on any electrode at {uv:g} µV below zero. "
                f"If the recording is not in {unit}, set Potential difference unit "
                f"to match it.")
        elif min(counts) >= ceiling:
            warnings.append(
                f"{method}: a spike nearly every refractory period on every electrode, "
                f"so {uv:g} µV is inside the noise. If the recording is not in "
                f"{unit}, set Potential difference unit to match it.")
    return warnings


def _run_step1_spike_detection(
    params: Params,
    recordings: list[RecordingInfo],
    output_root: Path,
    log: Callable[[str], None],
    should_cancel: CancelCheck = None,
    progress: RunProgress | None = None,
) -> None:
    if params.spike_source == "import":
        # Units sorted elsewhere: nothing to detect, and no voltage to load.
        from meanap.pipeline.import_step import run_sorted_import
        run_sorted_import(params, recordings, output_root, log,
                          should_cancel=should_cancel, progress=progress)
        return
    if not params.raw_data:
        raise ValueError("Raw data folder must be set to run step 1 (spike detection)")

    # Already a RunLog when run_pipeline called us; promoted here too so the
    # step can be run on its own (the tests do) and still honour the level.
    log = as_run_log(log, params.verbose_level)
    progress = progress or RunProgress()
    progress.begin("step1", items=len(recordings))

    spike_dir = output_root / "1_SpikeDetection" / "1A_SpikeDetectedData"
    cost_list = params.cost_list if isinstance(params.cost_list, list) else [params.cost_list]
    abs_thresholds_uv, uv_per_unit = _absolute_thresholds(params)

    # Recordings arrive with the next one already being fetched when the source
    # is remote, and each is released once its spike times are written — so a
    # batch's peak local storage is one or two recordings, not the dataset.
    source = _build_raw_source(params, log)
    # Set rather than passed, so a caller that substitutes its own source
    # factory — the remote tests do — doesn't have to know about progress.
    source.progress = progress

    # Continuing an interrupted run: these recordings' spike times are already
    # on disk, so the expensive part is done. Decided before the stream rather
    # than inside it — the stream hands a recording over only once it has been
    # fetched, so checking later would save the detection and still download
    # every finished recording, which on a remote source is most of the cost.
    already_detected = {
        rec.filename for rec in recordings
        if already_done(params, output_root,
                        spike_dir / f"{rec.filename}_spikes.npz", log)
    }
    if already_detected and source.remote:
        log(f"  {len(already_detected)} recording(s) already detected — their "
            f"raw data will not be fetched.")
    if not source.remote:
        # Recordings the sheet lists but the folder lacks are not work: found
        # now, a local stat each, rather than one by one as the loop reaches
        # them, so the bar is right from the first recording. The ones that
        # are there say how much detecting there is to do, from their headers,
        # which puts a number on the time left before any has been done.
        from meanap.pipeline.recording_probe import channel_samples

        sizes: list[int | None] = []
        for rec in recordings:
            if rec.filename in already_detected:
                continue
            try:
                raw = source.raw_file(rec.filename)
            except FileNotFoundError:
                progress.skip(rec.filename)
                continue
            sizes.append(channel_samples(raw.path))
        known = [n for n in sizes if n]
        if known:
            # Old-style .mat files cannot be sized without loading them; they
            # are taken to be the size of the rest.
            progress.expect_detection(sum(known) * len(sizes) / len(known), len(sizes))

    for rec, raw_path in stream_needing_work(
            source, recordings, already_detected.__contains__,
            depth=params.prefetch_depth, kind="ephys"):
        check_cancel(should_cancel)
        if rec.filename in already_detected:
            log(f"  [{rec.filename}] already detected — skipping")
            # Nothing was fetched for it, so there is no hold to drop.
            progress.item_done(rec.filename)
            continue
        if isinstance(raw_path, BaseException):
            progress.skip(rec.filename)
            log(f"  ! raw file not found, skipping: {rec.filename}"
                f" (looked for {', '.join(RAW_EXTENSIONS)})")
            continue

        log(f"  [{rec.filename}] loading raw data…")
        log.debug(f"      reading {raw_path}")
        # Within a recording, the bar moves by stage — loaded, then channel by
        # channel, then the checks — rather than only when the whole recording
        # is done, which on a small batch left it on 0% for minutes.
        progress.item_progress(0.0, f"{rec.filename} · loading raw data")
        # Detection reads one channel at a time, so it can take a MaxWell
        # recording as its uint16 counts — half the float32 copy, which on a
        # 1012-channel file is 2.4 GB a minute saved. The sorter wants a real
        # array, so it gets one.
        dat, channels, fs = load_raw_recording(
            raw_path, compact=params.spike_source == "detect")
        electrodes = raw_electrode_table(raw_path)
        if (params.channel_layout == FROM_FILE_LAYOUT and electrodes is None
                and params.spike_source == "detect"):
            raise ValueError(
                f"{rec.filename}: channel layout {FROM_FILE_LAYOUT!r} needs "
                "electrode positions from the recording's file, and this format "
                "has none (only MaxWell's records them). Pick the array's layout.")
        progress.item_progress(STEP1_LOADED, f"{rec.filename} · detecting spikes")
        log.detail(f"      {len(channels)} channels, {fs / 1000:g} kHz, "
                   f"{dat.shape[0] / fs:.1f}s "
                   f"({dat.nbytes / 1e6:.0f} MB of samples)")
        if params.signal_quality_check:
            from meanap.pipeline.signal_quality import run_signal_quality_check

            progress.item_progress(STEP1_LOADED, f"{rec.filename} · checking for spikes")
            run_signal_quality_check(params, rec, dat, channels, fs, output_root, log,
                                     xy=_map_positions(params, channels, electrodes))

        if params.spike_source == "sort":
            _sort_one_recording(params, rec, dat, channels, fs, output_root,
                                spike_dir, log)
            del dat
            source.unpin(rec.filename)
            source.release(rec.filename)
            progress.item_done(rec.filename)
            continue

        detect_params = SpikeDetectionParams(
            fs=fs,
            thresholds=params.thresholds,
            abs_thresholds_uv=abs_thresholds_uv,
            uv_per_unit=uv_per_unit,
            wname_list=params.wname_list,
            cost_list=cost_list,
            filter_low_pass=params.filter_low_pass,
            filter_high_pass=params.filter_high_pass,
            ref_period_ms=params.ref_period,
            wavelet_ref_period_ms=params.wavelet_ref_period_ms,
            n_spikes=params.n_spikes,
            template_multiplier=params.template_multiplier,
            template_ref_period_ms=params.get_template_ref_period,
            min_peak_thr_mult=params.min_peak_thr_multiplier,
            max_peak_thr_mult=params.max_peak_thr_multiplier,
            pos_peak_thr_mult=params.pos_peak_thr_multiplier,
            remove_artifacts=params.remove_artifacts,
        )

        if params.channel_layout == CUSTOM_LAYOUT:
            placed = set(get_coords_from_layout(layout_of(params))[0].tolist())
            import numpy as np

            unplaced = [int(c) for c in np.asarray(channels).ravel() if int(c) not in placed]
            if unplaced:
                log(f"  ! [{rec.filename}] {len(unplaced)} channel(s) are not in the "
                    f"custom layout and are left out of spatial plots: "
                    f"{', '.join(map(str, unplaced[:10]))}"
                    + (" …" if len(unplaced) > 10 else ""))
        log(f"  [{rec.filename}] detecting spikes ({len(channels)} channels)…")
        log.debug(f"      thresholds {params.thresholds}, absolute "
                  f"{abs_thresholds_uv} µV, wavelets "
                  f"{params.wname_list}, costs {cost_list}, "
                  f"band {params.filter_low_pass}-{params.filter_high_pass} Hz, "
                  f"refractory {params.ref_period} ms, "
                  f"artifact removal {'on' if params.remove_artifacts else 'off'}")
        with log.timed(f"      [{rec.filename}] detection"):
            result = detect_spikes_recording(
                dat, channels, fs, detect_params,
                max_workers=params.spike_detection_channel_workers,
                progress=_channel_progress(progress, rec.filename),
            )
        notes = None
        if params.stimulation_mode and params.stim_drop_artifact_spikes:
            detected = result
            result = _drop_stim_artifacts(params, rec, dat, channels, fs, result, log)
            if result is not detected:
                from meanap.pipeline.bundle_readme import STIM_ARTIFACT_NOTE
                notes = STIM_ARTIFACT_NOTE
        log.detail_lines(_describe_spikes(result, dat.shape[0] / fs))
        for warning in _absolute_threshold_warnings(result, abs_thresholds_uv, params,
                                                    dat.shape[0] / fs):
            log(f"  ! [{rec.filename}] {warning}")

        out_path = spike_dir / f"{rec.filename}_spikes.npz"
        save_spike_times_npz(
            out_path, result.spike_times, channels, fs,
            duration_s=dat.shape[0] / fs, electrodes=electrodes, notes=notes,
        )
        log(f"  [{rec.filename}] saved → {out_path.relative_to(output_root)}")

        # Mirrors MEApipeline.m creating a per-recording checks folder here.
        check_dir = output_root / "1_SpikeDetection" / "1B_SpikeDetectionChecks" / rec.group / rec.filename
        check_dir.mkdir(parents=True, exist_ok=True)

        from meanap.pipeline.plotting import (
            CHECKS_SUFFIX, compute_spike_check_data, draw_spike_check_figures,
            save_spike_check_data,
        )
        # The payload is written whatever the mode: it is what lets a bundle
        # carry these figures at all, and at ~40 KB against ~840 KB of PNG it
        # is cheaper than the pictures it replaces. Drawing is what express
        # mode skips, exactly as it skips every other rebuildable figure.
        progress.item_progress(STEP1_DETECTED, f"{rec.filename} · summarising checks")
        log(f"  [{rec.filename}] summarising spike detection checks…")
        checks = compute_spike_check_data(dat, result, params, rec.filename)
        save_spike_check_data(spike_dir / f"{rec.filename}{CHECKS_SUFFIX}", checks)
        if not params.express_mode:
            log(f"  [{rec.filename}] generating spike detection check plots…")
            draw_spike_check_figures(checks, check_dir)

        # Spike times and the checks are on disk; the raw voltage is no longer
        # needed. An Axion plate shared with other wells is kept until the last
        # of them is done.
        del dat
        source.unpin(rec.filename)
        source.release(rec.filename)
        progress.item_done(rec.filename)

    progress.phase_done()


def _drop_stim_artifacts(params: Params, rec, dat, channels, fs: float, result, log):
    """Step 1's detections without the ones in a stimulation blank.

    The detectors know nothing of stimulation, and the amplifier coming out of
    its blank steps the voltage by ~100 µV, which the bandpass turns into
    something spike-shaped: on the MCS test data every electrode gets one
    such "spike" 1.0–1.5 ms after every stimulus. The stim step has always
    dropped them (:func:`~meanap.stim.cleaning.clean_spikes_from_stim`); doing
    it here too keeps them out of the step-1 checks and of steps 2–4. Same
    windows, so the stim step's results are unchanged; a stimulating
    electrode also loses what falls in its own, longer blank. Its remaining
    spikes are kept here (the stim step leaves it out regardless).

    Event-driven stimulation (light, TTL) has no electrical artifact, and is
    left alone. If the stimuli cannot be found the detections are kept.
    """
    import numpy as np

    from meanap.pipeline.spike_detection import SpikeDetectionResult
    from meanap.pipeline.stim_step import _coords_for_channels
    from meanap.stim.cleaning import artifact_windows, in_windows
    from meanap.stim.detection import detect_stim_times
    from meanap.stim.events import EVENT_METHODS

    if params.stim_detection_method in EVENT_METHODS:
        return result
    try:
        sp = {**params.to_stim_params_dict(), "fs": fs}
        coords = _coords_for_channels(layout_of(params), channels)
        if params.stim_detection_method == "axionStimEvents":
            # The stimuli are the .raw file's events, as the stim step reads
            # them. A well they did not reach, or a file whose events name no
            # electrode (analysed as event-driven stimulation), has no blank.
            from meanap.stim.axion import ELECTRODES, AxionStimSource, stim_info_for_well

            ws = AxionStimSource([params.raw_data, params.stim_events_folder],
                                 lambda *_: None).for_recording(rec.filename)
            if ws is None or ws.kind != ELECTRODES:
                log(f"  [{rec.filename}] no electrical stimulation recorded for this well "
                    "in the .raw; keeping every detection.")
                return result
            stim_info = stim_info_for_well(ws, channels, coords, sp, lambda *_: None)
        else:
            stim_info = detect_stim_times(np.asarray(dat, np.float64), sp, channels, coords)
        starts, ends, own = artifact_windows(stim_info, sp)
    except Exception as e:                                  # noqa: BLE001
        log(f"  [{rec.filename}] Warning: could not find the stimuli ({e}); "
            f"keeping every detection.")
        return result
    if starts.size == 0:
        log(f"  [{rec.filename}] no electrical stimulation found; keeping every detection.")
        return result

    times, waves, dropped = {}, {}, 0
    for c, methods in result.spike_times.items():
        times[c], waves[c] = {}, {}
        for m, t in methods.items():
            t = np.asarray(t, float)
            out = in_windows(t, starts, ends)
            if c in own:
                out |= in_windows(t, *own[c])
            dropped += int(out.sum())
            times[c][m] = t[~out]
            w = result.spike_waveforms.get(c, {}).get(m)
            if w is not None:
                waves[c][m] = w[~out] if len(w) == len(t) else w
    log(f"  [{rec.filename}] {starts.size} stimuli: dropped {dropped} detection(s) "
        f"in the stimulation blank (all methods, all electrodes).")
    return SpikeDetectionResult(spike_times=times, spike_waveforms=waves,
                                thresholds=result.thresholds, channels=result.channels,
                                fs=result.fs)


def _sort_one_recording(
    params: Params,
    rec: RecordingInfo,
    dat,
    channels,
    fs: float,
    output_root: Path,
    spike_dir: Path,
    log,
) -> None:
    """Step 1 by spike sorting for one recording — the ``sort`` branch of
    :func:`_run_step1_spike_detection`. Writes the same ``_spikes.npz`` the
    detectors would, with units as its nodes, plus the sorting checks."""
    import numpy as np

    from meanap.pipeline.plotting_sorting import (
        SORTING_CHECKS_SUFFIX, draw_sorting_check_figures, save_sorting_check_data,
        sorting_check_data,
    )
    from meanap.pipeline.spike_sorting import (
        params_from_pipeline, sort_spikes_recording,
    )

    sort_params = params_from_pipeline(params)
    duration_s = dat.shape[0] / fs
    log(f"  [{rec.filename}] sorting spikes with {sort_params.sorter_name} "
        f"({len(channels)} channels)…")
    log.debug(f"      layout {layout_label(sort_params.channel_layout)}, band "
              f"{sort_params.freq_min:g}–{sort_params.freq_max:g} Hz, curation: SNR ≥ "
              f"{sort_params.curation_min_snr:g}, refractory violations ≤ "
              f"{sort_params.curation_max_rp_violation_frac:.0%} within "
              f"{sort_params.curation_refractory_ms:g} ms, rate ≥ "
              f"{sort_params.curation_min_firing_rate:g} Hz; keeping "
              f"{', '.join(sort_params.curation_keep_labels)}")
    # The sorter's scratch lives beside the spike files so it lands on the
    # same disk as the output (it holds a copy of the recording, not a
    # temp-sized file) and is easy to find when kept.
    work_dir = spike_dir / "sorting" / rec.filename
    with log.timed(f"      [{rec.filename}] sorting"):
        result = sort_spikes_recording(
            dat, channels, fs, sort_params, work_dir, log=log.detail,
            duration_s=duration_s)
    # The sorter removed its own folder; the shared parent goes once it is
    # empty, so a run that kept nothing leaves nothing.
    if work_dir.parent.is_dir() and not any(work_dir.parent.iterdir()):
        work_dir.parent.rmdir()

    n_units = len(result.channels)
    n_electrodes = len(np.unique(result.channels)) if n_units else 0
    log(f"  [{rec.filename}] {n_units} unit(s) on {n_electrodes} electrode(s) "
        f"→ nodes")

    out_path = spike_dir / f"{rec.filename}_spikes.npz"
    save_spike_times_npz(
        out_path, result.spike_times, result.channels, fs,
        duration_s=duration_s, waveforms=result.waveforms, units=result.units,
        params={
            "spike_source": "sort", "sorter": result.sorter_name,
            "sorter_version": result.sorter_version,
            "sorter_params": result.sorter_params,
            "channel_layout": sort_params.channel_layout,
            "band_hz": [sort_params.freq_min, sort_params.freq_max],
            "common_reference": sort_params.common_reference,
            "curation_min_snr": sort_params.curation_min_snr,
            "curation_refractory_ms": sort_params.curation_refractory_ms,
            "curation_max_rp_violation_frac": sort_params.curation_max_rp_violation_frac,
            "curation_min_firing_rate": sort_params.curation_min_firing_rate,
            "curation_keep_labels": list(sort_params.curation_keep_labels),
            "fs": fs, "duration": duration_s,
        })
    log(f"  [{rec.filename}] saved → {out_path.relative_to(output_root)}")

    check_dir = (output_root / "1_SpikeDetection" / "1B_SpikeDetectionChecks"
                 / rec.group / rec.filename)
    check_dir.mkdir(parents=True, exist_ok=True)
    checks = sorting_check_data(result, channels, sort_params.channel_layout,
                                rec.filename, params=sort_params)
    save_sorting_check_data(spike_dir / f"{rec.filename}{SORTING_CHECKS_SUFFIX}", checks)
    # The unit table is written whatever the mode: it is the record of what
    # the sorter found and what curation did with it.
    checks.write_unit_table(check_dir / "units.csv")
    if not params.express_mode:
        log(f"  [{rec.filename}] generating spike sorting check plots…")
        draw_sorting_check_figures(checks, check_dir)
