---
key: dimensionality
name: Dimensionality metrics (NMF, PCA and effective rank)
tab: Connectivity
labels: Network metrics; Network metrics  ·  NMF is switched on the CAT-NAP tab; NMF dimensionality; PCA dimensionality; Effective rank; Stop NMF sweep below gain; PCA on
params: compute_nmf, compute_pca, compute_eff_rank, nmf_plateau_gain, pca_method
image: nmf_plateau.png
related: inclusion, spatiotemporal
---
Three measures of how many independent activity patterns a recording holds. NMF and effective rank are most of what step 4 spends its time on, so you can switch them off. PCA is cheap.

## What it does

- **NMF dimensionality** (on by default) adds `num_nnmf_components`, `nComponentsRelNS` and the variance-explained-per-rank curve.
- **PCA dimensionality** (on by default) adds `num_pca_components`, `pcaComponentsRelNS`, `num_pca_components_var95`, `pcaVarExplainedPC1` and `pcaParticipationRatio`, and the `PCA_components` figure in each recording's folder: the first three components drawn on the array beside their time courses.
- **Effective rank** (on by default) adds `effRank`.

With NMF on, each recording's folder also gets an `nNMF` figure in the same layout, from a fit with at most three components.

All three come from the binned spike trains of every channel, not from the network, so they have the same value in every lag folder. Every other step-4 metric is cheap and always computed.

**Stop NMF sweep below gain** (default 0.005) controls only the variance-explained curve. That curve fits one NMF per rank, up to the number of active channels. The sweep stops once variance explained passes 95%, or once the best value in the last 10 ranks beats the best before them by less than this gain. Ranks after the stop are left empty (NaN) in `nnmf_var_explained` and `nnmf_residuals`. 0 fits every rank, as MATLAB does. In the picture the sweep passes 95% at rank 51 and skips the last 9 ranks.

**PCA on** (default correlation) chooses what PCA decomposes. Correlation z-scores every channel first, so a component says which channels vary together whatever their firing rates. Covariance only centres them, so the busiest channels dominate the first components.

## Choosing a value

- Leave all three on for a full analysis. NMF is the costly one: about 30 s for a 64-channel, 10-minute recording, against about 3 s for all the network metrics together.
- Switch NMF off for a quick first pass, or for spike-sorted data with hundreds of units. The NMF columns are then simply missing, and nothing else changes. PCA takes about a tenth of a second for the same recording, so it can stand in for NMF there.
- Keep the gain at its default unless you need the whole curve, for example to compare with MATLAB. The highest ranks cost the most, so stopping early saves most of the NMF time on big arrays.

## How MEA-NAP uses it

Step 4 runs each once per recording. The number of NMF components is found by a separate search against shuffled data, so the gain does not change `num_nnmf_components` or `nComponentsRelNS`. The gain applies in CAT-NAP too.

## Things to watch for

- In CAT-NAP the group title says so: NMF is switched on the CAT-NAP tab (off by default) and effective rank is always computed, so those two checkboxes here are greyed out. PCA, its method and the gain still apply. CAT-NAP runs PCA on each cell's activity in one-second bins.
- NMF uses random starts, and PCA's count is judged against random surrogates, so counts can differ by one between runs unless a seed is set.
- The NMF figure's components come from a fit with at most three components, not from the fit that gave `num_nnmf_components`: NMF components change with the number fitted.
