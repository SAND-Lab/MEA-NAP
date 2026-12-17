# Small arrays: which metrics to trust on 16 electrodes

Most of MEA-NAP's network metrics were designed with 60-electrode arrays in
mind. Many plates have far fewer electrodes per well: 16 on a 24- or 48-well
Axion plate, 12 or fewer on some multiwell MCS plates. A network metric
computed on 16 nodes is a different object from the same metric on 60. Some
metrics still say something useful; others are mostly noise, or are not even
defined.

This page answers two questions:

1. **Within a study where every recording has 16 electrodes**, which metrics
   can tell one culture from another?
2. **Across array sizes**, which metrics can be compared between a
   16-electrode and a 60-electrode recording?

The answers come from simulations with a known answer, not from one dataset,
so they apply whatever the cultures are. [How we tested](#how-we-tested)
explains the design and [Limits](#limits) what it does not cover.

## Short answer

For a 16-electrode array (a 4 × 4 block), across 480 simulated cultures:

| | Metrics |
|---|---|
| **Suitable** | `Dens`, `sigEdgesMean`, `sigEdgesTop10`, `CC_rawMean`, `PL_raw`, `Eglob`, `ElocMean`, `PCmean`, `PCmeanTop10`, `PCmeanBottom10`, `aveControlMean`, `aveControlTop25`, `NCpn1`, `NCpn3` |
| **Suitable within one array size only** (they scale with the number of electrodes) | `NDmean`, `NDtop25`, `NSmean`, `modalControlMean`, `modalControlPrctLessThanThreshold` |
| **Use with care** | `Q`, `nMod`, `Hub3`, `NCpn2` |
| **Not suitable** | `SW`, `SWw`, `CC` and `PL` (the null-normalised ones), `percentZscoreGreaterThanZero`, `percentZscoreLessThanZero`, `Hub4`, `NCpn4`, `NCpn5`, `NCpn6` |

The same lists hold for bursting and non-bursting cultures, at low and high
firing rates, and with either edge null. At the node level, strength, nodal
efficiency and average controllability still find the hubs on 16 electrodes;
per-node participation, within-module degree z and betweenness do not keep
their ranking.

## Why array size matters

A graph metric summarises how nodes are connected, and with 16 nodes there is
much less to summarise. Several things go wrong at once:

- **Few possible values.** With 16 nodes, a fraction of nodes can take only
  17 values, and the number of modules only a handful. `nMod`,
  `percentZscoreGreaterThanZero`, `Hub3`/`Hub4` and the node-cartography
  fractions (`NCpn1`–`NCpn6`) become coarse counts, and a difference between
  groups can be one node.
- **Percentile summaries collapse.** "Mean of the top 10%" of 16 nodes is one
  or two nodes.
- **Null models have little room.** Small-worldness (`SW`, `SWw`) and the
  normalised `CC`/`PL` compare the network with rewired lattices and random
  graphs of the same size and density. A 16-node network has few distinct
  rewirings, so the normalising values are themselves noisy and the ratio
  inherits that noise.
- **Modules need nodes.** Community detection finds structure even in random
  graphs, and the smaller the graph, the more (Guimerà, Sales-Pardo & Amaral
  2004). On 16 nodes the modularity `Q` of a culture with real modules and of
  one without is hard to tell apart.
- **Counts scale with size.** Node degree and node strength sum over a node's
  partners, so they grow with the number of electrodes. That does not make
  them unreliable on 16 electrodes, but it makes a 16-electrode value
  incomparable with a 60-electrode one (van Wijk, Stam & Daffertshofer 2010).

## How we tested

We simulated cultures with MEA-Sim, the simulator built into the Python GUI
(`meanap.sim`). Each simulated culture has a planted network and spike trains generated
from it. We recorded each one with an 8 × 8 grid of 64 electrodes at
200 µm pitch, then asked what a smaller array over the same culture would
have measured.

**480 cultures, drawn at random.** Each culture's settings were drawn
independently, so no conclusion is tied to one network type or activity
regime:

| Setting | Range |
|---|---|
| Planted network | random, modular (2–5 modules), hubs (2–6 hubs) or spatial |
| Planted density | 5–35% of pairs connected |
| Coupling strength | 0.05–0.3 (probability a spike drives a partner spike) |
| Mean firing rate | 0.5–5 Hz (log-uniform), spread across electrodes 0.3–1.0 SD of log rate |
| Network bursts | half the cultures: 0.02–0.2 bursts/s, 30–90% of electrodes join each |
| Slow shared state | 30% of cultures |
| Recording length | 300 s |

**Edges.** Edges were found with MEA-NAP's own step 3: STTC at a 10 ms lag,
kept where they beat the circular-shift null (the default) or, separately,
the interval-jitter null. Both nulls test each pair on its own, so the
network a 16-electrode array would have found over the same sites is exactly
the matching 16 rows and columns of the 64-electrode network. Every metric
was computed by step 4's own code.

**Smaller arrays.** For each culture we computed every metric on:

- all 64 electrodes, the reference for a ~60-electrode array;
- the four non-overlapping 4 × 4 quarters of the grid, the field of view of
  a 16-electrode well;
- pairs of non-overlapping random sets of 8, 12, 16, 24 and 32 electrodes,
  for how things change with size;
- the planted network itself, the true answer.

**What "suitable" means.** The main test is **split reliability**. Two
non-overlapping 16-electrode views of the same culture should rank the
cultures in the same order, because they recorded the same culture. We
measure that as a Spearman correlation across cultures. If two views of the
same culture disagree, the metric cannot tell cultures apart at that array
size, however many recordings a study has. We also checked:

- **Beyond density.** Split reliability after removing what density and mean
  node strength explain. A metric can look reliable only because, on 16
  nodes, it has become a stand-in for density.
- **Agreement with the full array and with the truth.** Whether the
  16-electrode value tracks the same culture's 64-electrode value and its
  planted network.
- **Bias.** How far the 16-electrode value sits from the 64-electrode one, in
  units of the spread between cultures. Large bias means values from
  different array sizes cannot be compared.
- **Definedness.** How often the metric comes out undefined or constant.

Per-node metrics were tested differently, since two non-overlapping views
share no nodes: within each culture, does a node's value on the 16-electrode
array rank the nodes as its value on the full array does, and as the planted
network does? For the cultures with planted hubs, can the metric pick the
hubs out?

Verdicts use these cut-offs: **not suitable** if split reliability is below
0.4 or the metric is undefined in more than 20% of recordings; **use with
care** if reliability is below 0.7, bias exceeds half the spread between
cultures, or almost nothing is left beyond density; **suitable** otherwise.
The cut-offs are a judgement call; the full numbers are in the files the
scripts write.

## Recording-level metrics

Split reliability for four metrics that behave differently, as the
network shrinks (random electrode subsets, circular null):


```{image} imgs/small_arrays/reliability-vs-n-light.png
:alt: Split reliability against number of electrodes for global efficiency, participation, small-worldness and modularity
:class: only-light
```

```{image} imgs/small_arrays/reliability-vs-n-dark.png
:alt: Split reliability against number of electrodes for global efficiency, participation, small-worldness and modularity
:class: only-dark
```

- **Global efficiency and participation** stay above 0.9 down to 12
  electrodes. The other metrics in the *Suitable* row behave the same way.
- **Small-worldness** climbs steadily with size, from about 0 at 8 electrodes
  to 0.64 at 32. Its problem is specifically small arrays: the null networks
  it is normalised by have too little room on 16 nodes. Normalised `CC`,
  `PL` and `SWw` follow the same curve.
- **Modularity** sits around 0.5 at every size from 8 to 32. It is a weak
  metric here on any array, and most of what it does track at 16 electrodes
  is density: once density and mean strength are accounted for, its
  reliability falls to 0.17–0.28.

Every recording-level metric, at every size:

```{image} imgs/small_arrays/recording-metrics-heatmap-light.png
:alt: Split reliability of every recording-level metric at 8 to 32 electrodes
:class: only-light
```

```{image} imgs/small_arrays/recording-metrics-heatmap-dark.png
:alt: Split reliability of every recording-level metric at 8 to 32 electrodes
:class: only-dark
```


## Node-level metrics

Two non-overlapping arrays share no nodes, so node-level metrics were scored
by whether a node keeps its rank among the other nodes when the array shrinks.
That can never reach 1: on the full array a node's value also counts its
connections to electrodes the small array does not see. The figure is for
comparing metrics with each other.


```{image} imgs/small_arrays/node-metrics-heatmap-light.png
:alt: Within-culture rank agreement of each node metric with the full array, at 8 to 48 electrodes
:class: only-light
```

```{image} imgs/small_arrays/node-metrics-heatmap-dark.png
:alt: Within-culture rank agreement of each node metric with the full array, at 8 to 48 electrodes
:class: only-dark
```

At 16 electrodes (circular null):

| Node metric | Rank agreement with the full array | Finds planted hubs (AUC), 16 electrodes | … on the full array |
|---|---|---|---|
| `NS` node strength | 0.71 | 0.93 | 0.95 |
| `ND` node degree | 0.71 | 0.61 | 0.70 |
| `Eloc` local efficiency | 0.69 | 0.90 | 0.95 |
| `MEW` mean edge weight | 0.67 | 0.92 | 0.95 |
| `CC_raw` clustering | 0.67 | 0.89 | 0.93 |
| `aveControl` average controllability | 0.65 | 0.92 | 0.95 |
| `NE` nodal efficiency | 0.64 | 0.92 | 0.94 |
| `modalControl` modal controllability | 0.63 | 0.09 (hubs are *low*) | 0.05 |
| `BC` betweenness | 0.40 | 0.87 | 0.87 |
| `Z` within-module degree z | 0.38 | 0.82 | 0.90 |
| `PC` participation (normalised) | 0.37 | 0.73 | 0.83 |
| `PC_raw` participation (raw) | 0.19 | 0.65 | 0.70 |

- **Finding hubs survives.** Strength, nodal efficiency, average
  controllability and the edge-weight metrics pick out the planted hubs
  almost as well on 16 electrodes as on 64. Degree is a poor hub detector at
  any size, because thresholded networks are often nearly complete.
- **Module-based node metrics do not.** Participation and within-module
  degree z depend on the module partition, and the partition is unstable on
  16 nodes. The modules found on 16 electrodes match the planted ones with an
  adjusted Rand index of 0.60, against 0.84 on 64, and a node keeps the same
  cartography role 75% of the time.


## Does it depend on the activity?

Cultures were split by whether they had network bursts and by firing rate
(above or below the median of 5 Hz, bursts included). Under the circular
null, every bursting culture ends up with a fully connected network: shifting
whole trains breaks the bursts apart, so the null cannot explain them and
every pair passes. The jitter null keeps bursts in the null, so its networks
stay sparser. Comparing the two separates the effect of bursts from the
effect of saturation.


```{image} imgs/small_arrays/activity-heatmap-light.png
:alt: Split reliability at 16 electrodes by bursting, firing rate and edge null
:class: only-light
```

```{image} imgs/small_arrays/activity-heatmap-dark.png
:alt: Split reliability at 16 electrodes by bursting, firing rate and edge null
:class: only-dark
```

- **The verdicts do not change.** No metric moves between *suitable* and
  *not suitable* with activity type, firing rate or null.
- **Quiet cultures are noisier.** Without bursts and at low rates, the
  weighted metrics drop from about 0.95 to 0.80–0.88: fewer spikes, noisier
  STTC. They stay suitable.
- **Modularity and `Hub3` look better in bursting cultures under the
  circular null** (0.5–0.7, against 0.1–0.3 without bursts). On a fully
  connected network they follow the edge weights rather than the network's
  structure; with the jitter null, where the network is sparser, the gap is
  smaller (`Q` 0.46–0.52). That is not a reason to report them.


## Comparing arrays of different sizes

The second question is whether a 16-electrode value can be compared with a
60-electrode one: a study pooling plates of different formats, or comparing
with published 60-electrode values. For that, a metric has to sit at the same
value on both arrays, not just be reliable on each.

| Metric | Shift from the full-array value (between-culture IQRs) | Rank agreement with the full array |
|---|---|---|
| `NDmean` | −2.0 | 0.93 |
| `NDtop25` | −4.1 | 0.86 |
| `NSmean` | −0.6 | 0.94 |
| `Q` | −1.8 | 0.34 |
| `nMod` | −1.0 | 0.18 |
| `modalControlMean` | −2.6 | 0.14 |
| `modalControlPrctLessThanThreshold` | +5.0 | −0.33 |
| `ElocMean` | +0.3 | 0.91 |
| `Dens`, `sigEdgesMean`, `sigEdgesTop10`, `CC_rawMean`, `PL_raw`, `Eglob`, `PCmean`, `aveControlMean` | within ±0.2 | 0.89–0.95 |

Degree and strength sum over a node's partners, so they shrink with the
array; use `Dens` and `sigEdgesMean` instead when sizes differ. Modal
controllability is reliable on 16 electrodes but does not track the
64-electrode value at all: it measures something different on a small array.

## Recommendations

For a study on 16-electrode arrays:

1. **Report** density, edge weights, global and local efficiency, raw
   clustering and path length, the participation means and average
   controllability. They are as reliable on 16 electrodes as on 60.
2. **Leave out** small-worldness (`SW`, `SWw`), the normalised `CC` and
   `PL`, the within-module z percentages, `Hub4` and the hub roles of node
   cartography (`NCpn4`–`NCpn6`, which are empty on 16 nodes).
3. **Treat modularity, the number of modules and `Hub3` as weak** on any
   array, and on 16 electrodes as mostly a stand-in for density.
4. **Comparing array sizes:** use density, not degree, and do not compare
   degree, strength, modal controllability, `Q` or `nMod` between a
   16-electrode and a 60-electrode recording.
5. **Check the number of active electrodes.** Step 4 uses only active ones.
   The suitable metrics hold up down to about 12 electrodes (reliability
   0.85 or more); at 8 several of them start to slip.
6. **Node level:** strength, nodal efficiency and average controllability
   still identify hubs. Do not interpret per-node participation, within-module
   z or betweenness on a single small array.

## Checking your own recordings

The results above are for a broad population of simulated cultures. To ask
the same question for cultures like yours, use MEA-Sim's **Array size** tab
(`meanap-sim`, tab 6):

1. **Add your recordings.** Add the step-1 spike files from your
   small-array recordings (`…_spikes.npz` or `…_spikes.mat`), one by one or
   a whole folder at a time. Each recording is fitted as in *Match my data*:
   firing rates and their spread, network bursts, slow shared activity and
   mean STTC. Its network density under your edge null is measured too.
2. **Choose your array and edge null.** The array can be a 4 × 4 block, a
   4 × 4 array with every other electrode (400 µm apart, close to Axion's
   16-electrode wells), 3 × 4, 3 × 3 or any custom shape. The edge null can be
   circular shift or jitter.
3. **Run it.** For each recording, cultures with its activity are simulated
   on an 8 × 8 grid of 64 electrodes. Spikes cannot show the wiring, so each
   culture draws one at random, and the cultures whose small-array subsets
   come closest to your recordings' density and mean STTC are kept. Your
   array is then laid on each culture at several non-overlapping places
   (four for each of the preset arrays).
4. **Read the verdicts.** Each metric gets the same split reliability as
   above, with a 90% bootstrap interval over cultures:

   | Verdict | Meaning |
   |---|---|
   | Suitable | Split reliability is 0.7 or more, and the interval stays above 0.4. |
   | Use with care | In between, or the interval is too wide to tell. Also used when a metric is reliable but adds little once density is accounted for, or ranks cultures unlike the 64-electrode grid. |
   | Not suitable | Split reliability is below 0.4, and the interval stays below 0.7. |
   | Not defined | The metric is undefined or nearly constant on this array. |

   Beside the verdicts, a reliability-by-size panel shows how each metric
   fares at 8 to 32 electrodes, so you can read off your typical number of
   active electrodes. Further tabs list per-node scores and how close the
   kept cultures came to each recording. Every table exports to CSV.

Add at least five recordings that span your study, such as both genotypes
and several ages. With fewer, the cultures differ mostly in the wiring drawn
for them rather than in activity. A run with six recordings takes about a
minute on a 32-core machine. Your recordings are read on your own computer
and nothing is uploaded.

## Limits

- **Electrode spacing.** A 16-electrode well is not a quarter of a
  60-electrode array. Axion's 16-electrode wells space electrodes 350 µm
  apart, against 200 µm here, and cover a different area. That matters for
  cultures whose connectivity falls off with distance; this study does not
  model it. The Array size tab's every-other-electrode layout (400 µm) gives
  an idea of the effect.
- **Simulated cultures.** MEA-Sim's networks are simpler than real ones. The
  conclusions are about what node count alone does to each metric, which a
  simulation can isolate and a real dataset cannot. They do not say a metric
  is valid on 60 electrodes, only whether 16 electrodes lose what 60 had.
- **Inactive electrodes.** Step 4 drops electrodes that are inactive or have
  no edges. On a 16-electrode well a few silent electrodes take the network
  to 12 or fewer nodes; the reliability-by-size figures above show what
  that costs.
- **The node floor.** MEA-NAP computes network metrics for any recording with
  at least `min_number_of_nodes_to_cal_net_met` active nodes, 3 by default.
  It does not stop you computing a metric this page marks as unsuitable.

## Reproducing this

The scripts are in `python/small_arrays/`:

```bash
python python/small_arrays/run_sweep.py 480 30   # cultures, workers: ~35 min on 30 cores
python python/small_arrays/analyse.py            # recording-level scores
python python/small_arrays/analyse2.py           # node-level and activity-stratified scores
```

Results are written to `local/small_network_suitability/`. Culture settings
are drawn from a fixed seed, so a rerun reproduces the same population.

## References

- Guimerà, R., Sales-Pardo, M. & Amaral, L. A. N. Modularity from
  fluctuations in random graphs and complex networks. *Phys Rev E* **70**,
  025101 (2004).
- van Wijk, B. C. M., Stam, C. J. & Daffertshofer, A. Comparing brain
  networks of different size and connectivity density using graph theory.
  *PLoS ONE* **5**, e13701 (2010).
