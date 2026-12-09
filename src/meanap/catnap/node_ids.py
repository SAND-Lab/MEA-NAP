"""Which cell each row of a CAT-NAP network node table describes.

A network is computed on the *active* cells only, so its node-level metrics
come in arrays of length ``aN`` and ``activeChannelIndex[i]`` says which entry
of the recording's full channel list node ``i`` is. The cell's id, the
``Channel`` every other table is keyed by (suite2p ROI index + 1), is
therefore ``channels[activeChannelIndex[i]]``.

Until CAT-NAP 1.36.1 the node table was written with ``Channel = i + 1``
instead: a row counter. It agrees with the real id only in a recording where
every cell is active, so any join of network metrics to cell types or to the
activity table paired most cells with another cell's metrics.

The repair needs nothing that isn't already in a run folder or bundle:
``activeChannelIndex`` is written into the node table, and
``TwoPhotonActivity_NodeLevel.csv`` lists every cell of each recording in the
order of the stored channel list. Rebuilding ``Channel`` from those two is
idempotent, so it is applied to every table read, old or new.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

__all__ = ["NETWORK_NODE_CSV", "ACTIVITY_NODE_CSV", "real_channels",
           "read_network_nodes"]

NETWORK_NODE_CSV = Path("4_NetworkActivity") / "NetworkActivity_NodeLevel.csv"
ACTIVITY_NODE_CSV = Path("2_NeuronalActivity") / "TwoPhotonActivity_NodeLevel.csv"


def real_channels(network: pd.DataFrame, activity: pd.DataFrame | None) -> pd.DataFrame:
    """*network* with ``Channel`` rebuilt from ``activeChannelIndex``.

    *activity* is the run's node-level activity table, read for each
    recording's full channel list in stored order. Rows are keyed by
    ``FileName`` and, in a multi-measure run, ``ActivityType``. A row whose
    recording is missing from *activity*, or whose index falls outside its
    channel list, keeps the ``Channel`` it had. That can't happen in a
    consistent run, and dropping the row would hide the problem.
    """
    if (network is None or network.empty or activity is None or activity.empty
            or "activeChannelIndex" not in network.columns
            or "Channel" not in activity.columns):
        return network
    keys = ["FileName"]
    if "ActivityType" in network.columns and "ActivityType" in activity.columns:
        keys.append("ActivityType")
    channel_lists = {
        key if isinstance(key, tuple) else (key,): group["Channel"].to_numpy()
        for key, group in activity.groupby(keys, sort=False)
    }
    index = pd.to_numeric(network["activeChannelIndex"], errors="coerce").to_numpy()
    fixed = network["Channel"].to_numpy(copy=True)
    for row, key in enumerate(network[keys].itertuples(index=False, name=None)):
        channels = channel_lists.get(key)
        i = index[row]
        if channels is None or not np.isfinite(i) or not 0 <= int(i) < len(channels):
            continue
        fixed[row] = channels[int(i)]
    out = network.copy()
    out["Channel"] = fixed.astype(network["Channel"].dtype, copy=False)
    return out


def read_network_nodes(root: str | Path) -> pd.DataFrame | None:
    """A run's network node table with real cell ids; ``None`` if it has none.

    For an ephys run, which writes no ``TwoPhotonActivity_NodeLevel.csv``, the
    table is returned as written: its ``Channel`` was always the electrode id.
    """
    root = Path(root)
    path = root / NETWORK_NODE_CSV
    if not path.is_file():
        return None
    network = pd.read_csv(path)
    activity_path = root / ACTIVITY_NODE_CSV
    if not activity_path.is_file():
        return network
    columns = ["FileName", "Channel"]
    header = pd.read_csv(activity_path, nrows=0).columns
    if "ActivityType" in header:
        columns.append("ActivityType")
    return real_channels(network, pd.read_csv(activity_path, usecols=columns))
