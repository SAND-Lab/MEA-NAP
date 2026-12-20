# PCA and NMF components

Step 4 describes each recording's population activity with two decompositions
of the same matrix, every channel's spike count in 100 ms bins
(`nmf_downsample_freq`, 10 Hz):

- **NMF** (non-negative matrix factorisation), as in MATLAB MEA-NAP;
- **PCA** (principal component analysis), in Python only.

Both give a number of components and a figure, per recording, that shows where
each component sits on the array and when it is active. Neither depends on the
STTC lag.

## PCA

PCA finds the directions along which the channels vary together. The first
component holds the most variance, the second the most of what is left, and so
on. It is one eigendecomposition, about 0.1 s for a 64-channel, 10-minute
recording, where NMF fits a model per rank and takes around 30 s. It is on by
default (`compute_pca`, "PCA dimensionality" on the Connectivity tab).

| Column | What it is |
|---|---|
| `num_pca_components` | Components that hold more variance than chance gives any one component. |
| `pcaComponentsRelNS` | That number divided by the number of channels that fired. |
| `num_pca_components_var95` | Components needed for 95% of the variance. |
| `pcaVarExplainedPC1` | Fraction of variance on the first component. |
| `pcaParticipationRatio` | (Σλ)² / Σλ² over the components' variances λ: 1 when one component holds everything, the channel count when all hold the same. |

All five are recording-level columns in `NetworkActivity_RecordingLevel.csv`,
with group comparison figures in `4B_GroupComparisons`.

**What counts as a component.** Twenty surrogate matrices are made by shifting
every channel in time by its own random offset, wrapping around the end. That
keeps each channel's firing rate and rhythm and removes only the timing between
channels. A component is counted when its variance is above the 95th percentile
of the surrogates' *largest* component. This is the surrogate form of the
Marchenko-Pastur bound used to count cell assemblies (Peyrache et al. 2010;
Lopes-dos-Santos et al. 2013). It is conservative: many weak patterns, each
below that line, count as none. `pcaParticipationRatio` and `effRank` describe
those.

**Correlation or covariance.** `pca_method` ("PCA on", under Advanced) chooses
what is decomposed. With `correlation`, the default, every channel is z-scored
first, so a component says which channels vary together whatever their firing
rates. With `covariance` channels are only centred, and the busiest channels
carry most of the variance.

## The figures

`4_NetworkActivity/4A_IndividualNetworkAnalysis/<group>/<recording>/PCA_components.png`,
beside the lag folders:

![PCA components of a simulated recording](imgs/pca_components.png)

*Simulated spikes on an Axion64 array: independent background firing plus three
planted assemblies (the two left columns, the two right columns, and the top
of the middle).*

- **Top left**: variance per component for the recording (blue) and the
  surrogates (grey). Components above the dashed "chance" line are counted.
- **Top right**: the binned activity that was decomposed.
- **Each row below**: one component. Left, its loading on every channel, drawn
  on the array. Red and blue are opposite signs: channels that rise as the
  others fall. Channels left out of the fit are grey. Right, its score over
  time.

`nNMF.png`, in the same folder when NMF is on, has the same layout:

![NMF components of a simulated recording](imgs/nmf_components.png)

Its top-left panel is variance explained against the number of components
fitted, with `num_nnmf_components` dashed. The components below come from a fit
with at most three components, not from the fit that gave the count. NMF
components are not nested: the first three of a 39-component fit are three
arbitrary pieces of it, often single electrodes, while a three-component fit is
the best three-component account of the recording.

On this simulated recording PCA counts 3 components and NMF's search counts 39.
The NMF search adds components for as long as the recording is reconstructed
better than its shuffled copy, which here stays true long after the three
assemblies are found.

MATLAB's `plotNMF.m` draws each component as its rank-one reconstruction, a
time-by-electrode image. The figure here draws the two factors separately,
which puts the electrode weights on the array.

## CAT-NAP

A CAT-NAP run computes the same PCA columns and draws `PCA_components.png`, with cells
at their positions in the field of view. The matrix is each cell's activity in
one-second bins, the one the raster figures draw, so a resumed run can redraw
it without the suite2p folder. `nNMF.png` is not drawn for CAT-NAP.

## Things to watch for

- `num_pca_components` is judged against random surrogates, so it can differ
  by one between runs when a component sits at the threshold. Set a random seed
  for reproducible counts. The other four values are exact.
- With correlation PCA, two quiet channels that fire together a few times can
  form a component of their own. Check which channels a component sits on.
- PCA's count and NMF's count answer different questions and need not agree.
- The figures are not drawn in express mode, and the results viewer does not
  show them yet. They are in the output folder and the HTML report.

## References

- Peyrache A, Benchenane K, Khamassi M, Wiener SI, Battaglia FP (2010)
  Principal component analysis of ensemble recordings reveals cell assemblies
  at high temporal resolution. *J Comput Neurosci* 29:309–325.
- Lopes-dos-Santos V, Ribeiro S, Tort ABL (2013) Detecting cell assemblies in
  large neuronal populations. *J Neurosci Methods* 220:149–166.
- Gao P *et al.* (2017) A theory of multineuronal dimensionality, dynamics and
  measurement. *bioRxiv* 214262.
- Lee DD, Seung HS (1999) Learning the parts of objects by non-negative matrix
  factorization. *Nature* 401:788–791.
