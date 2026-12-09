---
key: stats_subnetworks
name: Cell-type sub-networks
tab: Stats & ML
labels: Cell-type sub-networks; Same-size shuffles:; PC null networks:
params:
related: stats_analyses, stats_decoding
---
For a CAT-NAP run with cell-type calls, this analysis asks whether the cells of one type form a network of their own. For each marker, such as Mecp2 or PV, it compares the marker+ and marker− cells. A run without calls skips it.

## What it does

**Within and between cell types** asks whether cells connect more strongly to their own type than to the other: segregation, beyond each cell's overall strength and, where positions are known, distance. It is tested against shuffles of the labels among the labelled cells (figures 5H1–5H3). The results viewer's ⓘ on those figures opens a card explaining segregation, with cartoons of high and low segregation.

**MEA-NAP network metrics on each type's network** recomputes step 4's network metrics on the marker+ cells' network and on the marker− cells' network. The metrics are density, degree, strength, efficiency, clustering, path length, small-worldness, modularity, participation and controllability. Almost all of them change with network size, and the two types rarely come in equal numbers. Each value is therefore compared with the same metric on random cell sets of the same two sizes, and reported as a z (figures 5H4–5H5).

**Normalised participation coefficient** (off by default) adds step 4's normalised participation coefficient to those metrics. It compares how evenly each cell's connections spread across modules with the spread in rewired null networks.

## Choosing a value

**Same-size shuffles:** the number of random cell sets each recording is compared with. The Effort preset sets it (8, 20 or 50), and you can change it here.

- Running time is proportional to it: twice the shuffles, twice the time. Each shuffle scores two networks, so a recording and marker costs 2 × (shuffles + 1) network evaluations.
- 20 takes about 2–4 minutes for 126 recordings on 16 cores.
- 20 is enough to tell a real difference from a size effect. More shuffles sharpen p-values within one recording. The comparison across recordings rests on the number of cultures, not on this setting.

**PC null networks:** the number of null networks behind each normalised participation coefficient. The default is 20, against step 4's 100.

- Running time is proportional to shuffles × null networks: 2 × (shuffles + 1) × null networks per recording and marker. That is 840 null networks at the defaults.
- On one core, one null network takes about 0.1 s at 130 cells and 66% density, about 1.2 s at 450 cells and 40% density, and about 9 s at 450 cells fully connected. The time grows faster than the number of connections. A type's network is smaller than the whole, so these are upper bounds per network. For example, a 131-cell recording split into 9 PV+ and 117 PV− cells took 23 s at the defaults, against 4 s without the coefficient.
- On large, dense calcium networks this can mean hours per recording. Try it on a few recordings, or lower the shuffles, before running a whole dataset.
- The random error shrinks with the square root of the number of null networks: four times as many halves it. At 20, a network's mean moves by about 0.002 between runs, while cells differ from each other by 0.14–0.20. Only the network mean is used here, so 20 is enough. Step 4 uses 100 because it reports every cell's value.

The note under the boxes works out these counts for the current settings.

## How MEA-NAP uses it

The analysis reads the stored adjacency matrices and node table, so it needs a run that kept `ExperimentMatFiles`. It writes `subnetwork_recordings.csv` and `subnetwork_effects.csv`. With the metrics on, it also writes `subnetwork_metrics_recordings.csv` and `subnetwork_metrics_effects.csv`. The viewer draws per-recording figures of each type's network on demand.

## Things to watch for

- In a network where every pair is connected, the metrics that only look at which pairs are connected are the same for every cell set. Density, normalised clustering and small-worldness are examples. Their z is undefined, and the figures leave them out.
- On a fully connected network, the normalised participation coefficient's null networks can only reshuffle weights. It then measures where the strong weights sit, not which cells are connected, and it is close to 1 for every cell.
