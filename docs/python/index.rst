.. _python-index:

MEA-NAP for Python
====================

MEA-NAP's analysis pipeline — spike detection, neuronal activity, functional
connectivity, and network topology — is being ported from MATLAB to Python,
living alongside the original MATLAB codebase in the same repository. It ships
as an installable package (``meanap``) with a desktop GUI, a Python API you can
script against directly, and a self-contained HTML report viewer for browsing
results.

.. tip::

   New here? Start with :doc:`installation`, then :doc:`quickstart` — from a
   fresh clone to a rendered network plot in about five minutes, using the
   bundled example dataset.

.. grid:: 2
   :gutter: 3
   :margin: 0

   .. grid-item-card:: 🚀 Installation
      :link: installation
      :link-type: doc

      Install with ``uv`` and launch the ``meanap-gui`` desktop app.

   .. grid-item-card:: ⚡ Quickstart
      :link: quickstart
      :link-type: doc

      Run the bundled example dataset end-to-end and open the HTML report.

   .. grid-item-card:: 🖥️ GUI guide
      :link: gui-guide
      :link-type: doc

      Every tab in the desktop app — Data, Spike detection, Connectivity,
      Run, Results — field by field.

   .. grid-item-card:: 📥 Importing sorted data
      :link: sorted-import
      :link-type: doc

      Start from SpyKING CIRCUS, Kilosort/phy or SpikeInterface units —
      MaxWell HD-MEAs included — with light-stimulus and
      stimulus-triggered network analysis.

   .. grid-item-card:: ⌨️ Command line
      :link: command-line
      :link-type: doc

      Run a saved parameter file with ``meanap run`` — on a server, an HPC
      node, or in a script — with no window needed.

   .. grid-item-card:: 🔬 CAT-NAP (calcium imaging)
      :link: catnap
      :link-type: doc

      Analyze suite2p calcium-imaging recordings: denoising, peak detection,
      trace preview.

   .. grid-item-card:: 📈 Statistics & ML
      :link: stats-and-ml
      :link-type: doc

      Compare groups and ages, decode genotype from the features, and find
      out which metrics actually carry the difference.

   .. grid-item-card:: 🕸️ Network Viewer
      :link: network-viewer
      :link-type: doc

      Interactively explore functional connectivity from a completed run,
      with cell-type overlays.

   .. grid-item-card:: 📓 Notebook tutorial
      :link: notebooks/network-plotting-tutorial
      :link-type: doc

      Load a real MEA-NAP output file and drive the plotting API directly
      from Python — runnable, with real output baked in.

   .. grid-item-card:: ☁️ Remote data
      :link: remote-data
      :link-type: doc

      Analyse a dataset that doesn't fit on your disk: paste a Dropbox folder
      share link and recordings stream through a bounded cache.

   .. grid-item-card:: 📦 Express mode & bundles
      :link: express-mode
      :link-type: doc

      Skip the figures, ship one small ``.meanap`` file, and redraw any plot
      on demand — in PNG or editable SVG — with the built-in viewer.

   .. grid-item-card:: ♻️ Changing a batch
      :link: changing-a-batch
      :link-type: doc

      Add a recording, take one out, or combine separate runs into one
      pooled analysis — without analysing everything again.

   .. grid-item-card:: 🖧 Shared runs
      :link: shared-run
      :link-type: doc

      Split one batch across the computers you have — through a Dropbox or
      network folder — and pool the results on one of them.

   .. grid-item-card:: 📊 Output report
      :link: output-report
      :link-type: doc

      The self-contained, deep-linkable ``report.html`` viewer generated
      after every run.

   .. grid-item-card:: 🌊 Spatial & temporal autocorrelation
      :link: spatiotemporal
      :link-type: doc

      SA-λ, SA-∞ and TA-Δ₁ (Shinn et al. 2023), and the spatiotemporal model
      that tests how much of each graph metric they explain.

   .. grid-item-card:: 🧩 PCA and NMF components
      :link: pca
      :link-type: doc

      How many shared activity patterns a recording holds, and where each
      one sits on the array and when it is active.

   .. grid-item-card:: 🔬 Small arrays (16 electrodes)
      :link: small-arrays
      :link-type: doc

      Which network metrics still work on a 16-electrode well, which only
      within one array size, and which to leave out.

   .. grid-item-card:: ⏱️ Run times & memory
      :link: performance
      :link-type: doc

      How long a run takes, how it scales with cores, how much RAM it
      needs — and why a rewrite in C would not make it faster.

   .. grid-item-card:: 🔀 MATLAB vs. Python
      :link: matlab-vs-python
      :link-type: doc

      What's ported with exact parity, what's approximate, and what's not
      there yet — read this before relying on the Python port for real
      analysis.

   .. grid-item-card:: 📚 API reference
      :link: api/index
      :link-type: doc

      Auto-generated reference for the ``meanap`` package: pipeline steps,
      network plotting, CAT-NAP.

How the Python port relates to MATLAB
---------------------------------------

The Python port (``src/meanap/``) mirrors MATLAB's four core analysis steps —

1. Spike detection
2. Neuronal activity (firing rates, burst detection)
3. Functional connectivity (spike time tiling coefficient)
4. Network metrics (graph theory, node cartography, small-worldness, ...)

— and writes the same output folder structure the MATLAB pipeline produces,
so a Python run and a MATLAB run of the same data land in a comparable shape.
It is a genuine reimplementation, not a wrapper around MATLAB: no MATLAB
license or installation is required to use it.

The Python port is younger than the MATLAB pipeline and does not yet cover
every feature (statistical group comparisons across ages/genotypes, for
example, are not implemented yet). See :doc:`matlab-vs-python` for the
current, honest state of parity before you rely on it for a publication
figure.

.. toctree::
   :maxdepth: 2
   :hidden:

   installation
   quickstart
   gui-guide
   command-line
   spike-sorting
   sorted-import
   signal-quality
   unit-quality
   catnap
   network-viewer
   notebooks/network-plotting-tutorial
   output-report
   changing-a-batch
   shared-run
   express-mode
   stats-and-ml
   spatiotemporal
   pca
   small-arrays
   remote-data
   performance
   matlab-vs-python
   api/index
