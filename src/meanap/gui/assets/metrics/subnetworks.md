---
key: subnetworks
name: Cell-type sub-networks
also: celltype_subnetworks
level: concept
family: network
related: segregation, edges, Eglob, CC, Q, aN
---
A cell type's sub-network is its cells and the connections among them, cut out of the recording's whole network. Nothing is recomputed from the activity: the edges and their weights are the whole network's.

## What it measures

- **Network coloured by cell type** and **each cell type's subnetwork**: the run's own cell-type groups, drawn on the cells' positions.
- **marker+ and marker- sub-networks**: for one marker of the run's cell-type calls, the strongest 5% of connections among the labelled cells, split into + to +, - to - and + to - pairs. The second row ranks pairs by how much stronger they are than each pair's two cells' overall strength and distance predict, which is what the segregation score measures. Each column is headed by a drawing of the kind of pair it shows. Its panels give the share of that kind of pair that was drawn, as a multiple of the share of all pairs drawn: if type did not matter every kind would sit near 1×. The last column shows whether the recording is segregated: its segregation score as a line against the same score under 1000 shuffles of the labels (grey), with the z-score and p-value.
- **marker+ and marker- overlaid**: one node metric of the whole network (node degree, participation coefficient and so on), with the two types on one map: each cell coloured by type and sized by its value. Beside it, the two types' values as distributions, and the difference of their means against 1000 shuffles of the labels. Because the metric is the whole network's, the two types are measured on the same graph, and a type with few cells is still shown.
- **marker+ network** and **marker- network**: the per-recording network figures again, drawn on that type's sub-network alone, with its metrics computed for it.

## Reading the values

Almost every network metric changes with how many cells the network has, and the two types of a marker rarely come in equal numbers. A difference between a type's sub-network and the other's, or the whole network, can therefore be group size alone. The statistics step (5H4, 5H5) compares each type's sub-network with random cell sets of the same size from the same recording; read those z-scores for "is this type's network different", and these figures for where it is.

## How MEA-NAP calculates it

1. Each cell's type comes from the run's cell-type groups, or for a marker from `CellTypeCalls.csv` (+, - or no call; NeuN- cells are left out of the other markers).
2. The sub-network is the whole network's thresholded matrix restricted to those cells (`meanap.catnap.subnetwork`, and `render_celltype_network_figure` in `meanap.pipeline.render` for the viewer's figures). Its network metrics are computed as step 4 computes them, once per sub-network, and the cartography roles use the whole network's role boundaries.
3. The "stronger than expected" row fits each pair's expected weight from its cells' strengths and their distance (`expected_weights` in `meanap.stats.subnetworks`) and ranks pairs by weight minus that expectation.

## Things to watch for

- In dense networks (many calcium imaging networks connect 85-100% of pairs) each type's sub-network is close to fully connected. Binary measures such as density, degree, normalised clustering and small-worldness then carry no information, and only the weighted measures differ.
- Cells without a + or - call for the marker are left out of both sub-networks.
- In a run labelled from a cell-type calls file, the cell ids come from the stored network, not from the node table's Channel column (which CAT-NAP before 1.35.1 filled with a row counter).
