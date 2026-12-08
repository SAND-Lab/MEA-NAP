---
key: thresholds
name: Threshold spike detection
tab: Spike detection
labels: Thresholds; Relative thresholds (MAD multiplier below median); Absolute thresholds (µV below zero)
params: thresholds, abs_thresholds
image: sd_thresholds.png
related: spike_method, wavelets, refractory, bandpass
---
The threshold detector counts a spike wherever the filtered voltage dips below a line. A relative threshold puts the line a few noise levels under each trace's median; an absolute threshold puts it at a fixed voltage, the same on every electrode. Each number you enter runs the detector once.

## What it does
For each electrode, MEA-NAP measures the noise of the bandpass-filtered trace with a robust estimate that large spikes barely affect: σ = median(|x − mean|) / 0.6745, a MAD-based standard deviation. The threshold is median − k × σ, where k is the multiplier. Every dip below the line is a spike; after it, the detector ignores the trace for one refractory period, then moves the spike to the bottom of its trough.

The picture shows one trace with the lines for 3, 4 and 5 × MAD. Lower lines catch smaller spikes, but at 3 × MAD noise crosses the line too.

## Choosing a value
Enter one or more multipliers separated by commas. The default is **4, 5**; 3 is permissive and 6 conservative. 4–5 is the usual range for MEA data. Running several costs little, and each is saved as its own result: `thr4`, `thr5`, or `thr4p5` for 4.5.

**Absolute thresholds (µV below zero)** are optional. Enter one or more voltages separated by commas, such as **20, 30**: each draws a line that many µV below zero on every electrode. The sign doesn't matter, so 20 and −20 are the same line. Each is saved as its own result, `absthr_20`, `absthr_30`, or `absthr_12p5` for 12.5, alongside the relative ones. The line under the field lists the names, or says which entry is not a number.

## How MEA-NAP uses it
Step 1 runs every multiplier and every absolute threshold on every electrode and saves each in the spike file, and the spike detection checks show them all. The noise level is measured once per electrode over the whole recording. Later steps use a threshold result only if **Spike method for analysis** names it.

An absolute threshold is in µV whatever the recording is in: **Potential difference unit** on the Data tab converts it, so 20 µV is 0.00002 in an Axion recording, which is in volts. That setting is filled in from the files when the folder is read.

## Things to watch for
- **A wrong Potential difference unit moves an absolute line a million-fold.** Step 1 warns when an absolute threshold finds no spike on any electrode, or a spike every refractory period on all of them, which is what that looks like.
- An absolute threshold ignores how noisy each electrode is: a quiet electrode and a noisy one get the same line, so the noisy one gives more false spikes.
- To analyse a threshold result, the multiplier here and the name under **Spike method for analysis** must agree: a threshold of 4.5 gives `thr4p5`. Whole numbers give `thr4`, `thr5`, which that list does not offer.
- Only downward crossings count. Upward-going spikes are not detected.
- The threshold scales with each electrode's own noise, so a noisy electrode gets a lower line (further from zero) than a quiet one.

## References
Quiroga RQ, Nadasdy Z, Ben-Shaul Y (2004). Unsupervised spike detection and sorting with wavelets and superparamagnetic clustering. *Neural Comput* 16(8):1661–1687.
