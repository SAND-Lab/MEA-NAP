---
key: PCA
name: PCA components
also: num_pca_components, pcaComponentsRelNS, num_pca_components_var95, pcaVarExplainedPC1, pcaParticipationRatio
level: recording
family: network
related: NMF, effRank, aN
---
How many independent patterns of shared activity the recording holds, and how much of the activity the largest one carries, found with principal component analysis (PCA).

## What it measures

PCA finds the directions along which the channels' activity varies together. The first component is the single pattern that accounts for the most variance, the second the most of what is left, and so on. Each component has a weight for every channel (its loading) and a time course (its score).

- **num_pca_components**: the number of components that hold more variance than chance alignment between channels can give.
- **pcaComponentsRelNS**: that number divided by the number of channels that fired, so recordings with different numbers of active channels can be compared.
- **num_pca_components_var95**: the number of components needed to account for 95% of the variance.
- **pcaVarExplainedPC1**: the fraction of variance on the first component. High when one pattern, such as network bursts that recruit the whole array, dominates.
- **pcaParticipationRatio**: (Σλ)² ÷ Σλ², where λ are the components' variances. A continuous count of components: 1 when one component holds everything, the number of channels when all hold the same.

## Reading the values

- **num_pca_components** is a whole number from 0 up. 0 means no shared pattern beat chance: the channels fire independently at this time scale.
- **Few components and a large pcaVarExplainedPC1** mean a few shared patterns dominate. **More components and a participation ratio near the channel count** mean many independent patterns.
- A loading can be negative. A component with both signs separates channels that are active at different times.
- Like effective rank and NMF, this describes the activity, not the thresholded network.

## How MEA-NAP calculates it

`cal_pca` (`meanap.pipeline.pca`), called once per recording when PCA is on (this run: `{{param:compute_pca}}`):

1. Bin every channel's spikes into counts at `{{param:nmf_downsample_freq}}` Hz, the same matrix NMF uses. Channels with no more than one spike are left out.
2. Centre every channel, and with `{{param:pca_method}}` set to correlation also scale it to unit variance.
3. Take the eigenvalues of the channels' covariance: the variance on each component.
4. Make 20 surrogate matrices by shifting every channel in time by its own random offset, wrapping around the end. This keeps each channel's rate and rhythm and breaks the timing between channels.
5. **num_pca_components** counts the components whose variance is above the 95th percentile of the surrogates' largest component: more than chance gives any single pattern.

The `PCA_components` figure in each recording's folder shows the first three components: their loadings on the array and their time courses.

## Things to watch for

- The values do not depend on the STTC lag. They are the same in every lag folder.
- The surrogates are random, so num_pca_components can differ by one between runs when a component sits at the threshold. Set `{{param:random_seed}}` for reproducible results. The other four values are exact.
- With covariance PCA the channels with the highest firing rates carry most of the variance, so the first components follow them.
- The count is conservative: a weak pattern that holds less variance than chance could give one component is not counted, however many such patterns there are. pcaParticipationRatio and effective rank describe those.
- The count is not NMF's count. The two methods use different criteria, and NMF components are not ordered by variance.
- With correlation PCA, two quiet channels that fire together a few times can form a component of their own. The `PCA_components` figure shows which channels a component sits on.
- In CAT-NAP the matrix is each cell's activity in one-second bins.
- MATLAB MEA-NAP does not compute these.

## References

- Peyrache A et al. (2010) J Comput Neurosci 29:309–325. doi:10.1007/s10827-009-0154-6
- Lopes-dos-Santos V et al. (2013) J Neurosci Methods 220:149–166. doi:10.1016/j.jneumeth.2013.04.010
- Gao P et al. (2017) bioRxiv 214262. doi:10.1101/214262
