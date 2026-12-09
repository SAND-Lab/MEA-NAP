"""Network node rows must name the cell they describe.

CAT-NAP before 1.36.1 wrote ``Channel = i + 1`` for the i-th *active* node, so
whenever a cell below the activity threshold sat before others in the channel
list, every later network row was joined to the wrong cell. These tests pin the
writer to ``channels[activeChannelIndex]`` and check that every reader repairs
a table written the old way.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from meanap.catnap.node_ids import read_network_nodes, real_channels
from meanap.catnap.pipeline import _network_rows
from meanap.pipeline.spreadsheet import RecordingInfo

REC = "PREP1_7_P1_pupA_HET_DIV21"
# Suite2p ids + 1: raw ROIs 1 and 4 are not cells, so the ids are not 1..n.
CHANNELS = np.array([1, 3, 4, 6, 7, 9])
# Cells at positions 0 and 3 (ids 1 and 6) fall below the activity threshold.
ACTIVE = np.array([1, 2, 4, 5])
REAL = CHANNELS[ACTIVE]                     # [3, 4, 7, 9]
OLD = np.arange(1, len(ACTIVE) + 1)         # [1, 2, 3, 4], what was written
# A degree that identifies its cell, so a misjoin is visible in the values.
ND = REAL * 10.0


def _metrics() -> dict:
    return {"aN": len(ACTIVE), "activeChannelIndex": ACTIVE, "ND": ND,
            "Dens": 0.5}


def _network_table(channel) -> pd.DataFrame:
    return pd.DataFrame({"FileName": REC, "Grp": "HET", "DIV": 21.0,
                         "Lag": "1000mslag", "Channel": channel,
                         "activeChannelIndex": ACTIVE, "ND": ND})


def _activity_table() -> pd.DataFrame:
    return pd.DataFrame({"FileName": REC, "Grp": "HET", "DIV": 21.0,
                         "Channel": CHANNELS, "FR": CHANNELS * 0.1})


def test_writer_names_each_node_by_its_cell_id():
    rec = RecordingInfo(filename=REC, div=21.0, group="HET")
    _, rows = _network_rows([rec], {REC: {"1000mslag": _metrics()}}, {},
                            {REC: CHANNELS})
    df = pd.DataFrame(rows)
    assert df["Channel"].tolist() == REAL.tolist()
    assert np.array_equal(df["ND"].to_numpy(), df["Channel"].to_numpy() * 10.0)


def test_writer_without_channel_list_uses_position_in_full_list():
    # Matches the activity table's own fallback (1-based position), so the
    # two tables still join on the same key.
    rec = RecordingInfo(filename=REC, div=21.0, group="HET")
    _, rows = _network_rows([rec], {REC: {"1000mslag": _metrics()}}, {})
    assert pd.DataFrame(rows)["Channel"].tolist() == (ACTIVE + 1).tolist()


def test_repair_fixes_old_tables_and_leaves_fixed_ones_alone():
    act = _activity_table()
    repaired = real_channels(_network_table(OLD), act)
    assert repaired["Channel"].tolist() == REAL.tolist()
    again = real_channels(repaired, act)
    assert again["Channel"].tolist() == REAL.tolist()


def test_repair_keys_on_measure_in_a_multi_measure_run():
    # Two measures of one recording with different cell lists: each network
    # row must take its own measure's list.
    act = pd.concat([_activity_table().assign(ActivityType="peaks"),
                     _activity_table().assign(ActivityType="spks",
                                              Channel=CHANNELS + 100)])
    net = pd.concat([_network_table(OLD).assign(ActivityType="peaks"),
                     _network_table(OLD).assign(ActivityType="spks")])
    out = real_channels(net, act)
    assert out[out["ActivityType"] == "peaks"]["Channel"].tolist() == REAL.tolist()
    assert out[out["ActivityType"] == "spks"]["Channel"].tolist() == (REAL + 100).tolist()


def test_repair_keeps_rows_it_cannot_place():
    net = _network_table(OLD)
    net.loc[0, "FileName"] = "not_in_activity"
    out = real_channels(net, _activity_table())
    assert out["Channel"].iloc[0] == OLD[0]
    assert out["Channel"].iloc[1:].tolist() == REAL[1:].tolist()


def _write_run(root: Path, network: pd.DataFrame, *, twop: bool = True) -> None:
    (root / "4_NetworkActivity").mkdir(parents=True)
    (root / "2_NeuronalActivity").mkdir(parents=True)
    network.to_csv(root / "4_NetworkActivity/NetworkActivity_NodeLevel.csv", index=False)
    name = "TwoPhotonActivity_NodeLevel.csv" if twop else "NeuronalActivity_NodeLevel.csv"
    _activity_table().to_csv(root / "2_NeuronalActivity" / name, index=False)


def test_reader_repairs_a_catnap_run_but_not_an_ephys_one(tmp_path):
    _write_run(tmp_path / "catnap", _network_table(OLD))
    assert read_network_nodes(tmp_path / "catnap")["Channel"].tolist() == REAL.tolist()
    # Ephys node tables always carried the electrode id; leave them as written.
    _write_run(tmp_path / "ephys", _network_table(OLD), twop=False)
    assert read_network_nodes(tmp_path / "ephys")["Channel"].tolist() == OLD.tolist()


def test_mosaic_table_pairs_each_cell_with_its_own_network_metrics(tmp_path):
    from meanap.stats.celltypes import load_cell_table

    _write_run(tmp_path, _network_table(OLD))
    pd.DataFrame({"FileName": REC, "Channel": CHANNELS,
                  "celltype_Mecp2": ["+", "-", "+", "-", "+", "-"]}).to_csv(
        tmp_path / "2_NeuronalActivity/CellTypeCalls.csv", index=False)
    cells = load_cell_table(tmp_path)
    t = cells.table.dropna(subset=["ND"])
    assert sorted(t["Channel"]) == REAL.tolist()
    assert np.array_equal(t["ND"].to_numpy(), t["Channel"].to_numpy() * 10.0)
    # Inactive cells keep their activity row and get no network metrics.
    assert cells.table.loc[cells.table["Channel"].isin([1, 6]), "ND"].isna().all()


def test_node_level_stats_dataset_joins_activity_to_the_same_cell(tmp_path):
    from meanap.stats.dataset import load_dataset

    _write_run(tmp_path, _network_table(OLD))
    pd.DataFrame({"FileName": [REC], "Grp": ["HET"], "DIV": [21.0],
                  "Lag": ["1000mslag"], "Dens": [0.5]}).to_csv(
        tmp_path / "4_NetworkActivity/NetworkActivity_RecordingLevel.csv", index=False)
    ds = load_dataset(tmp_path, level="node")
    t = ds.table
    # FR = Channel * 0.1 and ND = Channel * 10 for the same cell.
    assert np.allclose(t["ND"], t["FR"] * 100)
