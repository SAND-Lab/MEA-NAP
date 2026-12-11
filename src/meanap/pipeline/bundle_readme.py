"""The ``README.md`` at the top of every ``.meanap`` bundle.

A bundle travels to people who do not have MEA-NAP, and increasingly what
opens it first is not a person but an LLM they have asked to "get the spike
times out of this". Both find a zip of ``.npz`` files whose key names make
sense only to someone who has read the code — and the plausible readings are
wrong in ways that run without error:

* ``spike_times_0_bior1p5`` is **column 0** of the recording, not electrode 0.
  The electrode is ``channels[0]``; reading the number as an electrode ID
  silently mislabels every electrode.
* A spike file holds every detection method that was run, side by side. Only
  one of them was analysed, and only ``params.json`` says which.
* A stimulation run drops the detections that fall in the stimulation blank
  before saving, and nothing in the arrays says so.
* Stimulus times are a plain CSV, but it is four folders deep; the ``.npz``
  payloads beside the matrices hold them too, packed as values + offsets.

So :func:`build_readme` writes a README for *this* run — which recordings,
which method, whether artifacts were dropped, where each recording's stimulus
table actually is — with recipes in Python and MATLAB. It is built from the
folder being packed, so it describes what is in the bundle rather than what a
run of this kind usually contains.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

__all__ = ["README_NAME", "build_readme", "SPIKE_FILE_README", "STIM_FIGURES_README",
           "STIM_CHECKS_README", "STIM_NETWORK_README"]

README_NAME = "README.md"

_SPIKE_DIR = Path("1_SpikeDetection") / "1A_SpikeDetectedData"
_INDIV_DIR = Path("2_NeuronalActivity") / "2A_IndividualNeuronalAnalysis"
_MAT_DIR = Path("ExperimentMatFiles")


# ── Notes stored inside the .npz files themselves ─────────────────────────────
#
# Stored as a ``README`` string array, so ``np.load(f).files`` lists it and
# ``print(np.load(f)["README"])`` shows it: whoever is handed one file on its
# own still gets the explanation. Every reader of these files looks keys up by
# name or prefix, so the extra key changes nothing for MEA-NAP itself.

SPIKE_FILE_README = """\
MEA-NAP spike times for one recording.

spike_times_<i>_<method>  spike times in SECONDS from the start of the recording,
                          for column <i> (0-based) of the recording, detected by
                          <method>.
                          <i> is NOT an electrode ID: the electrode is channels[<i>].
channels                  electrode ID of each column (for a spike-sorted file, the
                          electrode each unit sits on; see unit_* for the units).
fs                        sampling rate (Hz).   duration_s  recording length (s).
waveforms_<i>_<method>, threshold_<i>_<method>  the detected waveforms / threshold.

Several detection methods may be stored side by side. The one the analysis used is
"spikes_method" in the run's params.json ("sorted" when spike_source is "sort" or
"import"). Do not pool methods: they are alternative detections of the same spikes.
"""

STIM_ARTIFACT_NOTE = """\
Stimulation artifacts: detections inside each stimulus's blanking window were removed
before this file was saved (stim_drop_artifact_spikes), on every electrode and for every
method.
"""

STIM_FIGURES_README = """\
MEA-NAP stimulation payload for one recording (used to redraw its stimulation figures).

Per-electrode arrays are packed as values + offsets: for row i,
  x[i] = <name>[<name>_offsets[i] : <name>_offsets[i + 1]]
channel_name[i]   electrode ID of row i (rows are the recording's columns, in order).
stim_times        every stimulation pulse detected on that electrode, in seconds.
pattern           the stimulation pattern that electrode belongs to (0 = not stimulated).
spikes            the analysed spike times (seconds), after stimulation-artifact cleaning.

For stimulus event times prefer stim_events.csv (one row per trial, with its condition),
in 2_NeuronalActivity/2A_IndividualNeuronalAnalysis/<group>/<recording>/.
"""

STIM_CHECKS_README = """\
MEA-NAP stimulus-detection check payload for one recording (used to redraw the
detection check figures).

stim_times / stim_offsets  every stimulation pulse detected on each electrode, in
                           seconds; electrode i's pulses are
                           stim_times[stim_offsets[i] : stim_offsets[i + 1]], and its
                           ID is channel_names[i].
trace_*                    a down-sampled voltage envelope of a few electrodes.

For stimulus event times prefer stim_events.csv (one row per trial, with its condition),
in 2_NeuronalActivity/2A_IndividualNeuronalAnalysis/<group>/<recording>/.
"""

STIM_NETWORK_README = """\
MEA-NAP stimulus-network results for one recording.

Keys are <condition>__<epoch>__<lag>ms__<quantity>: epoch is baseline, evoked or post;
sttc is the STTC matrix, null_mean its null-model mean, sttc_thr the thresholded network.
Rows/columns follow channels (electrode IDs); stim_electrode marks the stimulating
electrodes, which are left out of every network (NaN). conditions lists the conditions.
The tables in StimNetwork_*.csv at the top of the run are drawn from these.
"""


# ── The bundle README ─────────────────────────────────────────────────────────

#: One line on each results table, by file name. A table not listed is still
#: listed in the README, just without a description.
_TABLES = {
    "NeuronalActivity_RecordingLevel.csv": "firing and burst metrics, one row per recording",
    "NeuronalActivity_NodeLevel.csv": "firing and burst metrics, one row per electrode "
                                      "(`Channel` is the electrode ID)",
    "NetworkActivity_RecordingLevel.csv": "network metrics, one row per recording and lag",
    "NetworkActivity_NodeLevel.csv": "network metrics, one row per active electrode and lag",
    "StimActivity_NodeLevel.csv": "response to stimulation, one row per electrode and "
                                  "pattern (`channel_id` is the electrode ID)",
    "StimNetwork_RecordingLevel.csv": "stimulus-network metrics per recording, condition, "
                                      "epoch and lag",
    "StimNetwork_NodeLevel.csv": "degree, strength and rate per electrode, condition and "
                                 "lag, in each epoch",
    "StimNetwork_NodeMetrics.csv": "node metrics per electrode, condition, lag, epoch and "
                                   "weighting",
    "StimNodeMetrics_RecordingSummary.csv": "node metrics per recording: baseline, evoked, "
                                            "post and change",
    "StimNodeMetrics_PairedTests.csv": "evoked vs baseline node metrics, tested across "
                                       "recordings",
    "StimNetworkSplitHalf_RecordingLevel.csv": "split-half reliability of stimulus networks",
    "StimConsistency_RecordingLevel.csv": "trial-to-trial consistency per recording",
    "StimConsistency_NodeLevel.csv": "trial-to-trial consistency per electrode",
    "signal_quality_summary.csv": "signal-quality summary, one row per recording",
    "TwoPhotonActivity_RecordingLevel.csv": "calcium activity metrics, one row per recording",
    "TwoPhotonActivity_NodeLevel.csv": "calcium activity metrics, one row per cell",
}

#: Descriptions for per-recording tables, matched on the end of the file name.
_TABLE_SUFFIXES = {
    "_signal_quality.csv": "signal quality, one row per electrode",
    "_unit_quality.csv": "spike-sorted unit quality, one row per unit",
}


def _read_json(path: Path) -> dict:
    try:
        with open(path) as fh:
            value = json.load(fh)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _analysed_method(params: dict) -> str:
    if params.get("spike_source") in ("sort", "import"):
        return "sorted"
    return str(params.get("spikes_method", "bior1p5"))


def _drops_stim_artifacts(params: dict) -> bool:
    """Whether step 1 removed detections in the stimulation blank (see
    ``runner._drop_stim_artifacts``): electrical stimulation, detected spikes."""
    from meanap.stim.events import EVENT_METHODS

    return (bool(params.get("stimulation_mode"))
            and bool(params.get("stim_drop_artifact_spikes", True))
            and params.get("spike_source", "detect") == "detect"
            and params.get("stim_detection_method", "longblank") not in EVENT_METHODS)


def _spike_file_facts(path: Path) -> dict | None:
    try:
        with np.load(path) as d:
            keys = d.files
            channels = np.asarray(d["channels"]).ravel() if "channels" in keys else None
            fs = float(np.asarray(d["fs"]).ravel()[0]) if "fs" in keys else None
    except Exception:                                       # noqa: BLE001
        return None
    methods = sorted({m.group(1) for k in keys
                      if (m := re.match(r"spike_times_\d+_(.+)$", k))})
    return {"channels": channels, "fs": fs, "methods": methods,
            "sorted": any(k.startswith("unit_") for k in keys)}


def _recordings_section(manifest: dict) -> list[str]:
    recs = manifest.get("recordings") or []
    if not recs:
        return []
    out = ["## Recordings", "", "| Recording | Group | DIV |", "|---|---|---|"]
    out += [f"| {r.get('filename', '')} | {r.get('group', '')} | {r.get('div', '')} |"
            for r in recs]
    return out + [""]


def _spikes_section(root: Path, params: dict) -> list[str]:
    files = sorted((root / _SPIKE_DIR).glob("*_spikes.npz"))
    if not files:
        return []
    method = _analysed_method(params)
    facts = _spike_file_facts(files[0]) or {}
    present = facts.get("methods") or []
    channels = facts.get("channels")
    rel = _SPIKE_DIR.as_posix()

    out = ["## Spike times", "",
           f"One file per recording: `{rel}/<recording>_spikes.npz` "
           "(a NumPy `.npz`, which is itself a zip of `.npy` arrays).", "",
           "| Key | What it is |", "|---|---|",
           "| `spike_times_<i>_<method>` | spike times in **seconds** from the start of the "
           "recording, for column `<i>` (0-based) of the recording |",
           "| `channels` | the electrode ID of each column: column `<i>` is electrode "
           "`channels[<i>]` |",
           "| `fs`, `duration_s` | sampling rate (Hz) and recording length (s) |",
           "| `waveforms_*`, `threshold_*` | detected waveforms and thresholds, if saved |",
           "| `README` | a short version of this section |", ""]

    warn = ["**Read this before using the spike times:**", "",
            "- **`<i>` is a column index, not an electrode ID.** Map it through "
            "`channels`."]
    if channels is not None and channels.size:
        warn[-1] += (f" In `{files[0].name}`, `spike_times_0_*` is electrode "
                     f"{int(channels[0])}, not electrode 0.")
    if len(present) > 1:
        warn.append(f"- **The files hold {len(present)} detection methods** "
                    f"({', '.join(f'`{m}`' for m in present)}). They are alternative "
                    "detections of the same spikes; never pool them.")
    warn.append(f"- **The analysis used `{method}`** (`spikes_method` in `params.json`). "
                "Use that method unless there is a reason not to.")
    if facts.get("sorted"):
        warn.append("- **These are spike-sorted units.** Each column is a unit; "
                    "`channels` repeats when one electrode has several units, and the "
                    "`unit_*` arrays identify them.")
    if _drops_stim_artifacts(params):
        warn.append("- **Stimulation artifacts were removed before saving.** Detections "
                    "inside each stimulus's blanking window were dropped on every electrode, "
                    "for every method, so there are no spikes in those windows by design.")
    out += warn + [""]

    example = files[0].name
    out += ["Python:", "", "```python", "import numpy as np", "",
            f'd = np.load("{rel}/{example}")',
            f'method = "{method}"',
            "spikes = {int(ch): d[f\"spike_times_{i}_{method}\"]",
            "          for i, ch in enumerate(d[\"channels\"])}   # electrode ID -> times (s)",
            "```", "",
            "MATLAB (`.npz` is a zip of `.npy` files; read them with "
            "[npy-matlab](https://github.com/kwikteam/npy-matlab)'s `readNPY`):", "",
            "```matlab",
            f"unzip('{rel}/{example}', 'spikes');",
            "channels = readNPY(fullfile('spikes', 'channels.npy'));",
            f"method = '{method}';",
            "spikes = cell(numel(channels), 1);   % spikes{k} is electrode channels(k)",
            "for k = 1:numel(channels)",
            "    spikes{k} = readNPY(fullfile('spikes', sprintf('spike_times_%d_%s.npy', k - 1, method)));",
            "end",
            "```", ""]
    return out


def _stim_section(root: Path, params: dict) -> list[str]:
    events = sorted((root / _INDIV_DIR).glob("*/*/stim_events.csv"))
    payloads = sorted((root / _MAT_DIR).glob("*_stimFigures.npz"))
    checks = sorted((root / _MAT_DIR).glob("*_stimChecks.npz"))
    if not (events or payloads or checks or params.get("stimulation_mode")):
        return []

    out = ["## Stimulus times", ""]
    if events:
        out += ["Use the per-recording **`stim_events.csv`**: one row per stimulus "
                "(trial), times in seconds from the start of the recording.", "",
                "| Recording | File |", "|---|---|"]
        out += [f"| {p.parent.name} | `{p.relative_to(root).as_posix()}` |" for p in events]
        out += ["", "| Column | What it is |", "|---|---|",
                "| `time_s` | onset of the stimulus: its first pulse (s) |",
                "| `condition` | what was stimulated. For electrical stimulation it is "
                "named by its electrodes: `45` one electrode, `12+13` pulsed together, "
                "`12>13` a sequence — or the label given in the spreadsheet. Compare "
                "recordings by this, not by `pattern_id` |",
                "| `pattern_id` | the condition's number within this recording (1-based) |",
                "| `electrodes` | the electrodes of the condition (electrical stimulation only) |",
                "| `last_pulse_ms` | the condition's last pulse, after its first (0 for a single "
                "pulse; electrical stimulation only) |", ""]
    else:
        out += ["This run wrote no `stim_events.csv` (it is written with the stimulus "
                "networks, `stim_network` in `params.json`), so the stimulus times are only "
                "in the payloads below.", ""]

    if payloads or checks:
        some = (payloads or checks)[0]
        rel = some.relative_to(root).as_posix()
        key, off, ids = (("stim_times", "stim_times_offsets", "channel_name") if payloads
                         else ("stim_times", "stim_offsets", "channel_names"))
        out += ["Every individual pulse, per electrode, is also in "
                f"`{_MAT_DIR.as_posix()}/<recording>_stimFigures.npz` and "
                "`<recording>_stimChecks.npz`. These are figure payloads: their per-electrode "
                "arrays are packed as values + offsets (each has a `README` key saying so). "
                "Only decode them if you need pulses rather than trials:", "",
                "```python", "import numpy as np", "",
                f'd = np.load("{rel}")',
                f'off = d["{off}"]',
                f'pulses = {{int(ch): d["{key}"][off[i]:off[i + 1]]   # electrode ID -> pulse times (s)',
                f'          for i, ch in enumerate(d["{ids}"])}}',
                "```", ""]
    return out


def _tables_section(root: Path) -> list[str]:
    tables = sorted(p for p in root.rglob("*.csv")
                    if p.name != "stim_events.csv" and not p.name.startswith("._"))
    if not tables:
        return []
    out = ["## Results tables", "",
           "Plain CSVs, readable without MEA-NAP.", "",
           "| File | Contents |", "|---|---|"]
    for p in tables:
        desc = _TABLES.get(p.name) or next(
            (d for suffix, d in _TABLE_SUFFIXES.items() if p.name.endswith(suffix)), "")
        out.append(f"| `{p.relative_to(root).as_posix()}` | {desc} |")
    return out + [""]


def _other_files_section(root: Path) -> list[str]:
    lines = []
    if (root / "params.json").is_file():
        lines.append("- `params.json` — every setting the run used (paths redacted).")
    lines.append("- `manifest.json` — what the bundle holds, for MEA-NAP's viewer.")
    if any((root / _SPIKE_DIR).glob("*_step1checks.npz")):
        lines.append(f"- `{_SPIKE_DIR.as_posix()}/*_step1checks.npz` — slices of the voltage "
                     "the spike-detection check figures are drawn from. Not spike times.")
    if any((root / _MAT_DIR).glob("*_adjM.npz")):
        lines.append(f"- `{_MAT_DIR.as_posix()}/*_adjM.npz` — the functional-connectivity "
                     "(STTC) matrices: `adjM<lag>mslag` thresholded, `adjM<lag>mslag_raw` "
                     "before thresholding; rows and columns follow `channels`.")
    if any((root / _MAT_DIR).glob("*_stimNetwork.npz")):
        lines.append(f"- `{_MAT_DIR.as_posix()}/*_stimNetwork.npz` — stimulus-network "
                     "matrices per condition, epoch and lag (see its `README` key).")
    if any((root / _MAT_DIR).glob("*_catnap.npz")):
        lines.append(f"- `{_MAT_DIR.as_posix()}/*_catnap.npz` — CAT-NAP's per-recording "
                     "state: adjacency matrices, cell coordinates and activity.")
    if (root / "2_NeuronalActivity" / "ephys_results.json").is_file() or \
            (root / "4_NetworkActivity" / "netmet_results.json").is_file():
        lines.append("- `*_results.json` — the same metrics as the CSVs, as MEA-NAP's "
                     "viewer reads them.")
    return ["## Other files", ""] + lines + [""]


def build_readme(root: Path | str, manifest: dict) -> str:
    """The README for the output folder at *root*, as it is about to be packed."""
    root = Path(root)
    params = _read_json(root / "params.json")
    name = manifest.get("pipeline_name") or manifest.get("mode") or "MEA-NAP"
    if params.get("stimulation_mode") and manifest.get("mode") == "ephys":
        name = "MEA-Stim"
    version = manifest.get("version")
    if name == "MEA-Stim":
        version = (manifest.get("versions") or {}).get("meastim", version)
    if version in (None, "", "unknown"):
        version = None

    out = ["# MEA-NAP run bundle", "",
           f"Results of a {name} analysis run"
           + (f" (version {version})" if version else "") + ".", "",
           "**This `.meanap` file is a zip archive.** Rename it to `.zip`, or open it with "
           "any unzip tool (Python: `zipfile.ZipFile(path).extractall(dest)`; MATLAB: "
           "`unzip(path, dest)`). Every path below is inside it. MEA-NAP opens the file "
           "as it is, to view or redraw the figures — and its **Export data** (on the View "
           "results page, or in the results viewer) writes the spike times, stimulus "
           "times, tables and matrices below as plain CSV or MATLAB files, or as one "
           "NumPy `.npz`.", "",
           "Times are in seconds from the start of each recording. Electrodes are "
           "identified by the electrode IDs in each file's `channels` array.", ""]
    out += _recordings_section(manifest)
    out += _spikes_section(root, params)
    out += _stim_section(root, params)
    out += _tables_section(root)
    out += _other_files_section(root)
    return "\n".join(out).rstrip() + "\n"
