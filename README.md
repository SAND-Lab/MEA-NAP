
![mea-nap-logo-transparent](https://github.com/user-attachments/assets/7bc2606f-e35f-4a03-a8f2-488360cd7c1f)

# MEA Network Analysis Pipeline (MEA-NAP)

<!-- news:start -->

> [!NOTE]
> **Latest news** · [all news](https://analysis-pipeline.readthedocs.io/en/latest/news/index.html)
>
> - **[MEA-NAP gets a new look!](https://analysis-pipeline.readthedocs.io/en/latest/news/2026-11-19-simple-view.html)** (19 Nov 2026): MEA-NAP (python version) is redesigned to have a much more user-friendly interface. Enjoy!
> - **[MEA-NAP now runs faster](https://analysis-pipeline.readthedocs.io/en/latest/news/2026-11-19-express-mode.html)** (19 Nov 2026): MEA-NAP will now use express mode by default.
> - **[MEA-NAP in Python: beta release](https://analysis-pipeline.readthedocs.io/en/latest/news/2026-10-20-python-beta.html)** (20 Oct 2026): MEA-NAP is now available in Python (beta). It is much faster and adds a lot of new features; the MATLAB version is still supported.
>
> [**Download the app**](https://analysis-pipeline.readthedocs.io/en/latest/python/installation.html#the-desktop-app-easiest) (Windows, Mac) · [**Install from source**](https://analysis-pipeline.readthedocs.io/en/latest/python/installation.html#from-the-source-code) · [**Quickstart**](https://analysis-pipeline.readthedocs.io/en/latest/python/quickstart.html) · [**MATLAB vs Python**](https://analysis-pipeline.readthedocs.io/en/latest/python/matlab-vs-python.html) · [**Send us feedback**](https://github.com/SAND-Lab/MEA-NAP/discussions)

<!-- news:end -->

![Visitors](https://api.visitorbadge.io/api/visitors?path=https%3A%2F%2Fgithub.com%2FSAND-Lab%2FAnalysisPipeline&label=Visitors&countColor=%23263759)
[![Documentation Status](https://readthedocs.org/projects/analysis-pipeline/badge/?version=latest)](https://analysis-pipeline.readthedocs.io/en/latest/?badge=latest)


[**What is MEA-NAP?**](#mea-pipeline)
| [**Documentation**](https://analysis-pipeline.readthedocs.io/en/latest/)
| [**Citing MEA-NAP**](#citing-mea-nap)
| [**Features**](#features)
| [**Installation**](#installation)
| [**How to use the pipeline**](#how-to-use-the-pipeline)
| [**Video tutorials**](https://youtube.com/playlist?list=PLdR-JtcxaofB_IrGrIOEamsXWPg8iBnIq&feature=shared)
| [**Example dataset**](#example-dataset)
| [**Troubleshooting**](#troubleshooting)
| [**Contributing**](#contributing)


## What is MEA-NAP?

Alterations in synaptic function, and other cellular processes that affect neuronal communication, can alter the trajectory of network development in neuronal circuits.  New tools are needed for studying network function at the cellular-scale that are accessible to cellular neuroscientists and stem cell biologists recording microelectrode array (MEA) data from 2D and 3D rodent or human-derived neuronal cultures. Our microelectrode array (MEA) network analysis pipeline (MEA-NAP) combines methods for studying network function using graph theoretical and other network metrics that are commonly applied at the whole brain level (e.g., fMRI data) and in other fields of network science. The aim of the pipeline is to facilitate comparisons of microscale network function from MEA recordings including functional connectivity, network topology, and network dynamics.  These network features facilitate comparison of information processing and computational efficiency.  Thus, microscale network function can provide a platform for testing new therapeutic strategies, including pharmacologic therapies and stimulating specific nodes in the network to modulate network function, to address information processing deficits in neurologic disease models.

MEA-NAP is a streamlined diagnostic and analytic tool for microscale network activity data obtained using microelectrode arrays. MEA-NAP provides a straight forward way for new and experienced MATLAB users to quickly compare spike detection methods, neuronal activity (including firing rate and burst detection), functional connectivity, network topology (including network metrics from graph theory), and network dynamics. MEA-NAP performs batch analysis of an experimental dataset (e.g., MEA recordings from wild-type and knock-out cultures at multiple developmental time points). MEA-NAP produces summary plots and performs statistics on these features and organizes the output figures in a convenient file structure. The user can then identify network-level developmental or genotypic differences in their MEA dataset. The pipeline is written in `MATLAB` and was designed for experimentalists with little or no experience with network analysis.  Experienced users will find the batch analysis and automatic figure generation convenient for examining both individual network and group comparisons. 

<table>
  <tr>
    <td width="50%"><img src="docs/news/imgs/simple-view/analyse.png" alt="Setting up a run in the MEA-NAP Python app"></td>
    <td width="50%"><img src="docs/news/imgs/simple-view/viewer.png" alt="The MEA-NAP results viewer"></td>
  </tr>
</table>

The MEA-NAP Python app. On the left, setting up a run: one question at a time, each checked as you answer it. On the right, the results viewer, where you browse every figure of a run, read values off them and compare recordings.

## Documentation

Please see our [detailed documentation for MEA-NAP users at our read-the-docs page](https://analysis-pipeline.readthedocs.io/en/latest/).

You can view **our video tutorials** at [YouTube](https://youtube.com/playlist?list=PLdR-JtcxaofB_IrGrIOEamsXWPg8iBnIq&feature=shared) or download the MEA-NAP GUI tutorial video at the [Harvard Dataverse](https://doi.org/10.7910/DVN/Z14LWA). 

## Citing MEA-NAP

**Our manuscript describing MEA-NAP is now published in Cell Reports Methods**  

![cell-reports-MEA-NAP-cover](https://github.com/user-attachments/assets/1ebc8697-cff9-44ef-959e-1d430614b3a0)


Timothy PH Sit, Rachael C Feord, Alexander WE Dunn, Jeremi Chabros, David Oluigbo, Hugo H Smith, Lance Burn, Elise Chang, Alessio Boschi, Yin Yuan, George M Gibbons, Mahsa Khayat-Khoei, Francesco De Angelis, Erik Hemberg, Martin Hemberg, Madeline A Lancaster, Andras Lakatos, Stephen J Eglen, Ole Paulsen, Susanna B Mierau. **MEA-NAP: A flexible network analysis pipeline for neuronal 2D and 3D organoid multielectrode recordings.** Cell Reports Methods, 4, 100901, November 8, 2024. [doi:10.1016/j.crmeth.2024.100901.](https://www.cell.com/cell-reports-methods/fulltext/S2667-2375(24)00291-1)

## Features

![Network pipeline steps](docs/imgs/MEANAPoverview.png)

MEA-NAP compares metrics for functional connectivity, network topology, and network dynamics.  This includes many graph theoretical metrics from the Brain Connectivity Toolbox (commonly applied to study networks at the whole brain macro scale) to microscale functional networks from MEA recordings of neuronal cultures or brain organoid slices. This is achieved using cutting-edge methods for determining significant functional connections including the spike time tiling coefficient and probablistic thresholding.  MEA-NAP also includes state-of-the-art normalization techniques for graph metrics to facilitate comparison of different sized networks. MEA-NAP includes the first implementation at the microscale of node cartography, for classifying nodal roles within the network, and effective rank, for calculating the number of subcommunities within the microscale networks based on their activity patterns.  New features also include control theoretical metrics to identify nodes that can drive network activity and dimensionality reduction using non-negative matrix factorization to characterize patterns of activity observed in the network.  Applications to 3D human cerebral organoid, 2D human iPSC-derived and mouse neuronal cultures are highlighted in our MEA-NAP [manuscript](https://www.cell.com/cell-reports-methods/fulltext/S2667-2375(24)00291-1).

Importantly, MEA-NAP analyses the MEA experiments through batch analysis automatically adjusting scaling and production of comparison plots to the whole dataset.  This allows users new to network neuroscience to identify the most interesting network-level features in their dataset to explore further.  The plots can also be exported as png (e.g., for adding to presentations or posters) or svg (e.g., for adjusting font or color in Illustrator or Affinity Designer). **For Axion Biosystems users, please use version 1.10.2 or later.  There was an error previously in the orientation of MEA grid plots (flipped on the diagonal), which has now been corrected.**

Learn more about the network features and validation tools in MEA-NAP in [the full documentation](https://analysis-pipeline.readthedocs.io/en/latest/meanap-methods.html).

You can see our [MEA-NAP FENS poster](https://www.dropbox.com/s/by23wlgch4oyygm/SAND_FENS_Poster_2022_06_29.pdf?dl=0) we presented at the 2022 Federation of European Neuroscience Societies (FENS) Forum.  

## Installation

For new users, please see [Setting up MEA-NAP](https://analysis-pipeline.readthedocs.io/en/latest/setting-up-meanap.html).

For experienced users, clone the github repository to a location of your choice (e.g., your desktop folder):

```
git clone --branch v1.11.0 https://github.com/SAND-Lab/MEA-NAP.git
```

To confirm you have the appropriate version of Matlab and Matlab toolboxes installed, please [see the MEA-NAP systems requirments](https://analysis-pipeline.readthedocs.io/en/latest/system-requirements.html). Our [detailed documentation for MEA-NAP](https://analysis-pipeline.readthedocs.io/en/latest/) provides step-by-step instructions for formatting your data and running MEA-NAP.

To get the cutting edge of the pipeline, which includes the latest features / bug fixes but may introduce new errors, do:

```
git clone https://github.com/SAND-Lab/MEA-NAP
```

## How to use the pipeline

To quickly get started, open `MEApipeline.m` in matlab. The MATLAB code is in the [`matlab/`](matlab/) folder of MEA-NAP.

You will first need to ensure that [your data has been converted to mat files](https://analysis-pipeline.readthedocs.io/en/latest/setting-up-meanap.html#prepare-your-data-for-mea-nap) with the appropriate variables and that you have [created a spreadsheet](https://analysis-pipeline.readthedocs.io/en/latest/setting-up-meanap.html#prepare-batch-analysis-csv-file) (csv file) with the names of your mat files for each recording and their group and ages to guide the batch analysis.

> The conversion step applies to the MATLAB pipeline. The [Python pipeline](python/README.md) reads Multichannel Systems `.h5` and MC_DataTool `.raw` exports, and Axion `.raw` recordings, directly, so you can point it at your data as it comes off the recorder and skip the conversion.

If your data is in the right format, you can then press run in `MEApipeline.m`.  The guided user interface (GUI) will prompt you to select the location of the folder where you downloaded MEA-NAP, the folder with your data, and the name and location of the batch analysis csv or xlsx file.  Then the batch analysis will run autonomously. 

**New users can watch our video tutorial** at [https://www.youtube.com/watch?v=oxFyqRyemRM](https://www.youtube.com/watch?v=oxFyqRyemRM) or download the video at the Harvard Dataverse [https://doi.org/10.7910/DVN/Z14LWA](https://doi.org/10.7910/DVN/Z14LWA). 

For advanced MATLAB users, in `matlab/MEApipeline.m`, you can read through the instructions to [customize your choice of parameters](https://analysis-pipeline.readthedocs.io/en/latest/guide-for-advanced-users.html).  Many of these parameters can also be changed in the GUI by selecting "Show Advanced Settings."

You can find the [full documentation on our MEA-NAP read-the-docs website](https://analysis-pipeline.readthedocs.io/en/latest/).

## Example dataset

An example MEA dataset with the corresponding batch analysis file is available at the Harvard Dataverse [https://doi.org/10.7910/DVN/Z14LWA](https://doi.org/10.7910/DVN/Z14LWA). The output folder including all the analysis and figures generated by MEA-NAP from this dataset is also available at the Dataverse.

## Troubleshooting

**If you experience an error whilst running MEA-NAP, please download MEA-NAP again from our Github webpage.**  We routinely update MEA-NAP as we add new features, solve errors created by edge cases, or fix other issues. 

For most issues, please use the Issues tab on github and open a new issue,
e.g., see an example issue [here](https://github.com/SAND-Lab/AnalysisPipeline/issues/1).

For SAND Lab users or collaborators: If it is urgent or requires long discussion with multiple lab members, you can also send a message on Slack or email.

## Contributing

### Code

We are always keen to have collaborators who are interested in contributing to the application of network metrics and/or code in MEA-NAP.  Please let us know if you are interested.  

For current SAND users and collaborators, please see [contributing code instructions](https://analysis-pipeline.readthedocs.io/en/latest/how-to-contribute.html) in the MEA-NAP documentation.

### Documentation: How to build read-the-docs website locally

The documentation of this toolbox is managed using read-the-docs and sphinx. To build and test the website on your local computer, you first need a python environment (eg. see [anaconda](https://www.anaconda.com/products/distribution)), then you want to install sphinx

```
pip install sphinx
```

and some extra packages used in this documentation

```
pip install sphinx-hoverxref
```

and also install the theme used for the documentation website:

```
pip install furo
```

then navigate to the folder containing the documentation, which should be in `/your/path/to/AnalysisPipeline/docs/`, then do:

```
make html
```

you can then open your website in `_build/html/index.html`, and read the "How to contribute" section of the website to learn more about editing the documentation.


