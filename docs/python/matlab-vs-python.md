# MATLAB vs. Python: what's ported, what's approximate, what's missing

The Python port is a genuine reimplementation of MEA-NAP's core analysis
steps, actively validated against real MATLAB output. This page summarizes
that validation honestly, so you know what to trust and what to
double-check before using the Python port for a publication figure.

```{admonition} For contributors
:class: seealso
This page is the short, user-facing summary. The full engineering log — with
exact test names, fixture files, and line-by-line gotchas for anyone touching
`src/meanap/pipeline/` — lives in
[`python/PIPELINE_PORT_STATUS.md`](https://github.com/SAND-Lab/MEA-NAP/blob/main/python/PIPELINE_PORT_STATUS.md)
in the repository.
```

## Three kinds of "parity" with MATLAB

Not every metric *can* match MATLAB bit-for-bit, and that's expected rather
than a bug — it's worth understanding the three categories before reading the
table below:

::::{grid} 1
:gutter: 2

:::{grid-item-card} ✅ Exact parity
Deterministic computations validated to match MATLAB's own output to
floating-point precision (e.g. `~1e-15`). Spike time tiling coefficient,
electrode coordinate lookup, core graph metrics (degree, density, clustering,
path length, efficiency, betweenness centrality) all fall here.
:::

:::{grid-item-card} 🎲 Deterministic given the same random input
Some MATLAB steps use randomization that is *never seeded* — even two MATLAB
runs of the same recording produce different numbers here. For these, the
Python port validates that its **formulas** match MATLAB exactly when fed the
*same* random intermediate result, without trying to reproduce MATLAB's
specific RNG stream (which isn't reproducible even between two MATLAB runs).
This covers significance thresholding (step 3), community detection and the
normalized participation coefficient, and small-worldness's null models.

Unlike MATLAB, the Python port can make these repeatable **between its own
runs** — see [Reproducible runs](#reproducible-runs) below.
:::

:::{grid-item-card} 🧮 Algorithm differs, not just RNG
Non-negative matrix factorization (NMF) uses `scikit-learn`'s coordinate
descent solver rather than MATLAB's Alternating Least Squares — a genuinely
different algorithm, not just a different random seed. Treat
`num_nnmf_components` and related outputs as approximate.

The variance-explained curve (`nnmf_var_explained`, `nnmf_residuals`) also
stops early by default: once it passes 95%, or rises by less than
`nmf_plateau_gain` (0.005) over 10 ranks. MATLAB fits every rank up to the
number of active nodes; set `nmf_plateau_gain` to 0 to do the same.
:::

::::

## Step-by-step status

| Step | Status |
|---|---|
| **1. Spike detection** | Exact ports: threshold methods (`thr4`, `thr5`) and the flagship `bior1.5` wavelet method reproduce MATLAB's spikes exactly (F1 = 1.0). Python adds a 0.5 ms wavelet refractory period by default (see below); set it to 0 for identical output. |
| **2. Neuronal activity** (firing rates, bursts) | Exact parity confirmed field-by-field against MATLAB's own summary CSVs, when fed the same spike times. |
| **3. Functional connectivity** (STTC) | The STTC computation itself has exact parity. Significance thresholding is inherently non-reproducible between runs (see above) — this is true of MATLAB too. |
| **4. Network metrics** | Core graph metrics (ND, NS, density, clustering, path length, global/local efficiency, betweenness centrality) have exact parity. Modularity-dependent metrics (participation coefficient, module z-score, rich club, node cartography, hub classification, small-worldness) have exact parity *given the same community assignment* — the community assignment itself is stochastic in both MATLAB and Python. Controllability metrics are fully ported. NMF-based metrics are approximate (different algorithm, see above). |

(reproducible-runs)=
## Reproducible runs

Steps 3 and 4 are stochastic — edge significance thresholding, community
detection, the null models behind the normalized participation coefficient and
small-worldness, and NMF all draw random numbers. By default (and in MATLAB,
always) those draws are unseeded, so running the same data twice gives slightly
different `Q`, `nMod`, `SW`, `PC`, `Z` and node-cartography roles.

Tick **Fixed random seed** on the Run tab (or set `Params.random_seed` to
an integer) and the whole run becomes repeatable: the same input plus the same
seed produces byte-identical `NetworkActivity_RecordingLevel.csv` and
`NetworkActivity_NodeLevel.csv`, regardless of how many CPU cores the machine
has or what order the recordings finish in. Record the seed alongside your
results when you publish a figure.

This makes the port repeatable against *itself*. It does not make it match
MATLAB — MATLAB's own numbers aren't repeatable between MATLAB runs either, for
the same reason.

## Resuming a previous run

Steps don't have to be re-run from scratch. Set **Start at step** to where you
want to pick up, tick **Use prior analysis**, and point **Previous analysis
folder** (Data tab) at an earlier `OutputData…` folder. Whatever the starting
step needs — spike times from step 1, adjacency matrices from step 3 — is read
from that folder, and everything from the starting step onwards is recomputed
into a *new* output folder. The previous run is never modified.

Two useful consequences:

- **The raw recordings don't need to be available** to resume at step 2 or
  later; the spike files carry everything the later steps need. (Spike files
  written by versions before this feature are the exception — those still fall
  back to reading the raw recording for its duration.)
- **You get told up front** if the previous folder doesn't hold what the
  starting step needs, instead of the run finishing "successfully" with empty
  result tables.

If you have spike times from somewhere other than a MEA-NAP run, point
**Spike-detected data folder** at them instead — it's searched the same way.

## Where the Python port goes further

**No file conversion step.** MATLAB requires every recording to be converted to
a `.mat` holding `dat`/`channels`/`fs` before analysis. The Python port reads
the recorder's own formats instead, dispatching on file content rather than
extension:

| Format | Equivalent MATLAB conversion | Verified against |
|---|---|---|
| Multi Channel Systems `.h5` | `matlab/Functions/convertMCSh5toMat.m` | the `.mat` that converter produces — traces bit-exact |
| Multi Channel Systems `.raw` (MC_DataTool export) | `matlab/Functions/convertRawToMat/MEAbatchConvert.m` / `MEA_load_bin.m` | that converter's `.mat`, from a real 10-minute export — same channels and sampling rate, traces equal up to MATLAB's constant offset (below), identical spike times |
| Axion `.raw` | `matlab/Functions/convertRawToMat/rawConvertFunc.m` | Axion's own `AxisFile` MATLAB toolbox — traces bit-exact |
| `.mat` v7 and v7.3 | — | both read; MATLAB's own loaders |
| MaxWell `.raw.h5` | none — Python only | SpikeInterface's `read_maxwell` — µV bit-exact, same electrode IDs and positions |

Beyond skipping a slow step, this avoids the storage duplication (a converted
`.mat` is often larger than the recording it came from) and, for Axion, the
memory cost: MATLAB's `LoadData` materialises the whole plate, while the Python
reader converts only the well being analysed.

Two consequences worth knowing:

- An Axion `.raw` is a whole plate, so one file supplies many recordings. Name
  them `<file stem>_<well>` in your spreadsheet — the same names
  `rawConvertFunc.m` gives the files it writes, so existing spreadsheets work
  unchanged. See [Axion plates](axion-plates).
- Units follow the source, as they do after conversion: µV for MCS and
  MaxWell, volts for Axion. Set **Potential difference unit** accordingly.

- MATLAB's `MEA_load_bin.m` subtracts the header's `ADC zero` (32768) from
  every MC_DataTool export, but a signed export, which its instructions ask
  for, is already centred on zero. Its traces therefore sit at a constant
  −32768 × µV/AD (about −2 mV); Python's are centred. Filtering removes the
  offset, so spikes are the same.

MCS `.mcd` files still need exporting, to `.h5` or to `.raw` with MC_DataTool.

**Absolute spike thresholds** (`absThresholds` / `abs_thresholds`) run in both
pipelines as extra methods named `absthr_<µV>`, each value a line that many µV
below zero, converted to the data's units by the potential difference unit. In
MATLAB they once took the value as given in the data's own units, so a positive
number flagged nearly every sample and the same number meant volts for Axion
data; and a negative decimal (−12.5) gave an invalid field name and stopped
detection. Both now work as above. On a synthetic recording in volts the two
pipelines find the same `absthr_…` spikes on every electrode, each two samples
later in MATLAB than in Python, the same constant offset their `thr…` spikes
show.

**A refractory period for the wavelet detectors.** In MATLAB, `refPeriod`
applies only to the threshold detectors; the wavelet path (`bior1.5` and
friends) has never had one beyond the CWT's internal 0.1 ms. The transform
fires at more than one scale on a single spike, and peak alignment then puts
both detections on the same trough — on a dense culture that was 5–6 % of a
busy electrode's `bior1.5` spikes, every one of them a re-detection of the
previous trough (all pairs closer than 0.5 ms; none of the pairs further
apart). The Python port applies `wavelet_ref_period_ms` after alignment,
**default 0.5 ms**, which removes exactly those. It is deliberately not the
full `refPeriod`: on a busy electrode most spikes 0.5–2 ms apart are distinct
neurons firing in a burst, and a 2 ms period discards half of them — which is
what the threshold detectors do. Set it to `None` (0 in the GUI) for the old
behaviour and exact parity with MATLAB's `bior1.5` output.

**Spike sorting.** Step 1 can sort spikes into units instead of detecting
them per electrode, making each neuron a node — see [Spike
sorting](spike-sorting.md). Not available in the MATLAB pipeline.

**Importing sorted data and light stimulation.** Step 1 can instead read units
sorted elsewhere (SpyKING CIRCUS, Kilosort/phy, SpikeInterface), take
electrode positions from each recording (MaxWell HD-MEAs), and MEA-Stim can
analyse event-driven stimuli such as light flashes from TTL markers or an
event CSV, including evoked-vs-baseline networks and noise correlations — see
[Importing spike-sorted data](sorted-import.md). Not available in the MATLAB
pipeline.

**Axion stimulation (`axionStimEvents`).** Both pipelines read the stimulated
electrodes and times from the `.raw` file's stimulation records, with no CSV
(see [Axion stimulation](gui-guide.md#axion-stimulation)). Two differences.
Some AxIS files leave a stimulation's electrode list empty and name the driven
channel array only in the stimulation program stored beside it; Python reads
the electrodes from there, where Axion's MATLAB loader, and so MATLAB, finds
none. And when no record in a file names an electrode (LED stimulation),
MATLAB gives the wells no stimulation, while Python analyses the times as
event-driven stimulation.

**Half-violins stop at the metric's limits.** Both pipelines evaluate a
violin's density three bandwidths past the data on either side, so it tails
off smoothly. MATLAB lets those tails run wherever the Gaussian kernel takes
them — a density or correlation violin above 1, a firing rate below 0. Python
cuts them at the metric's theoretical range (`meanap.pipeline.metric_limits`),
which is separate from the axis ranges the comparison plots are drawn on. On a
detected-spikes MEA run with a built-in layout, network size and the number of
active electrodes stop at the array's electrode count, and node degree and
node strength at one less. A spike-sorted run has no such cap, since several
units can share an electrode.

**A second null for edge thresholding.** MATLAB keeps an edge when its STTC
beats circular-shift surrogates, which shift each spike train whole. Python
also offers **interval jitter** (Connectivity tab → Surrogates;
`prob_thresh_null="jitter"`). Each spike moves within a fixed window, by
default 5 × the lag. Every train keeps its rate profile, network bursts
included, so an edge means timing finer than the window beyond what the two
rate profiles explain. Circular shift stays the default, and with it the edges
match earlier runs exactly.

**Grounded electrodes are grey in every electrode heatmap.** MATLAB greys
them out in the firing-rate heatmap only; its burst heatmaps are never passed
the grounded list, so a grounded electrode shows there as a silent one. Python
greys them out in all of them, and keeps them out of each heatmap's colour
range.

## Known gaps

- **No group-level statistical comparisons yet.** MATLAB's step 5 (comparing
  network features across ages/genotypes with statistics) is not implemented
  — the Python port currently produces per-recording, per-lag results plus
  batch-scaled plot variants, not MATLAB's full `RecordingsByGroup`/
  `GraphMetricsByLag` group-comparison figures and CSVs.
- **`Custom` channel layouts come from a file, not a drawing.** MATLAB lets
  you draw a custom electrode layout; the Python port reads one from a `.csv`
  or `.xlsx` table instead (see the GUI guide's *Custom layouts*). The
  built-in `MCS60`, `Axion64` and `Axion16` (and `MCS59`, `MCS60old`, still
  accepted from old settings files) have confirmed exact coordinate parity
  against MATLAB.
- **No single combined output `.mat` file.** MATLAB writes one
  `<recording>_<output>.mat` per recording containing `Info`/`Params`/
  `spikeTimes`/`Ephys`/`adjMs` together. The Python port instead writes
  `.npz`/`.json`/`.csv` per step (see the [output report](output-report.md)
  page for the full folder layout) plus a per-recording adjacency `.npz`.
- **Spatial/temporal autocorrelation metrics exist only in Python.**
  `SA_lambda`, `SA_inf`, `TA_global` and `TA_regional` (Shinn et al. 2023),
  plus the optional spatiotemporal null model, are computed by default in
  both MEA-NAP and CAT-NAP. MATLAB lists them as optional metrics, but the
  functions `ExtractNetMet.m` calls for them are not in the repository and
  its temporal-autocorrelation path is an unfinished stub, so there is no
  MATLAB output to compare against. See
  [Spatial and temporal autocorrelation](spatiotemporal.md).
- **PCA dimensionality exists only in Python.** `num_pca_components`,
  `pcaVarExplainedPC1`, `pcaParticipationRatio` and the `PCA_components`
  figure. The `nNMF` figure is drawn differently from `plotNMF.m`: each
  component's electrode weights on the array beside its time course, from a
  fit with at most three components. See
  [PCA and NMF components](pca.md).
- **Some diagnostic-only plots are not ported**: the null-model-iteration
  convergence plot, and log-scaling on two of the step-2 burst heatmaps
  (cosmetic axis transform, not exercisable on the bundled example data since
  it has no detected bursts).

## Performance expectations

The slowest parts of a full pipeline run are, by design, the parts that are
doing genuine repeated-sampling statistics rather than being slow to
implement:

- **Step 3** re-runs STTC significance thresholding (default 200 circular-shift
  surrogates) per lag, per recording.
- **Step 4**'s normalized participation coefficient runs 100 degree-preserving
  network randomizations per (recording, lag).

Neither of these is a Python-vs-MATLAB speed question — MATLAB pays the same
cost for the same statistical rigor. A full run on the bundled two-recording
example dataset takes a few minutes; see [Quickstart](quickstart.md) if you
just want to see steps 1–2 (fast) without waiting for 3–4.
