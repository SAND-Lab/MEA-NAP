---
key: segregation
name: Segregation (same-type preference)
also: segregation_distadj, segregation_raw, within_pos, within_neg, between
level: concept
family: network
image: segregation.png
related: subnetworks, edges, NS
---
Whether cells connect more strongly to cells of their own type than to cells of the other type. Types here are a marker's two states, for example PV+ and PV− cells. In the picture, lines are the strongest 30% of connections, thicker for stronger. A line takes its type's colour within a type and is grey between types.

## What it measures

Among the cells labelled + or − for a marker, segregation is the mean connection weight within a type minus the mean weight between the two types:

segregation = (mean weight + to + and − to −) − (mean weight + to −)

It is positive when cells prefer partners of their own type, zero when type makes no difference, and negative when cells prefer the other type. 5H1 shows it in three versions, with the three mean weights it is built from (**marker+ to marker+**, **marker− to marker−**, **marker+ to marker−**):

- **Segregation** (the main one): computed after removing what each pair's weight is expected to be from its two cells' overall strength.
- **Segregation, distance-corrected**: also removes what the distance between the two cells predicts. It is only available when cell positions are known.
- **Segregation, uncorrected**: the plain difference of mean weights.

## Reading the values

Each value is reported as a **z against shuffled labels**: the same cells and the same network, with the + and − labels shuffled among them 1000 times. z = 0 means the network looks the way it would if type did not matter. z = 2 means the observed value is two standard deviations above the shuffles. The shuffles keep both group sizes, so a z is never a group-size effect. Across recordings, 5H1 averages the z of each genotype, with a random intercept per culture.

Two kinds of network look segregated without any same-type preference, and that is what the two corrections are for:

![Two networks that look segregated without being so](segregation_traps.png)

- **One type is simply more connected.** If a pair's weight is the product of its cells' strengths, with + cells at strength S and − cells at s, then + to + pairs weigh S², − to − pairs s², and mixed pairs S·s. The within-type mean (S² + s²)/2 exceeds S·s by (S − s)²/2 whenever the strengths differ, so the uncorrected score comes out positive with no preference at all. Removing each cell's strength takes this away (bold, left).
- **The types sit apart.** Nearby cells are more correlated in calcium imaging. If one type sits in one part of the field of view, its pairs are closer together and so more strongly connected. The distance-corrected score takes this away (bold, right).

When the three versions agree, the preference is not explained by strength or position. When only the uncorrected one is positive, one type is just more connected. When the distance correction removes it, the types are separated in space, which can still be biology (they grow apart) but is not a wiring preference.

## How MEA-NAP calculates it

1. **The cells.** For each recording and marker, the cells in the network (step 4's active cells) that are labelled + or −. NeuN− cells are left out of the other markers. A recording needs at least 5 cells of each state.
2. **The weights.** These come from the run's stored thresholded adjacency matrix. Absent connections count as zero.
3. **The expected weights.** For the strength correction, each pair's expected weight is its two cells' strengths multiplied together and divided by the total (the expectation weighted modularity uses). The distance correction fits strength and a weight-against-distance curve together. Segregation is computed on the weights minus these expectations (`expected_weights` in `meanap.stats.subnetworks`).
4. **The null.** The labels are shuffled among the same cells 1000 times (`subnetwork_permutations`) and the statistic is recomputed each time. The z is the observed value minus the shuffles' mean, divided by their SD, and P is a two-sided permutation p.
5. **Across recordings.** 5H1 fits each genotype's mean z with a random intercept per culture, pooled over age. 5H2 shows each recording across age. P-values are FDR-corrected within each marker, genotype, contrast and age.

The pictures above are toy networks scored by this code.

## Things to watch for

- In very dense networks (most calcium imaging networks after DIV28 connect 95–100% of pairs), segregation is about the weights only. Whether a pair is connected at all carries no information there.
- A recording with few cells of one type has few distinct shuffles, so its z is noisy. The mean across recordings is what to read.
- Segregation says nothing about whether a type's own network is unusual, for example more efficient or more clustered. 5H4 and 5H5 answer that, against random cell sets of the same size.
