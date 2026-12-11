"""共通評価セルのテストで共有する補助定義。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.analysis.urban_params.canonical_grid import make_cell_id
from src.common import rq3_limited
from src.common.analysis_dataset import IN_ANALYSIS_AREA_COLUMN, LST_VALID_RATIO_COLUMN
from src.common.evaluation_cells import CELL_ID_COLUMN

N_CELLS = 300


# 30m・ブロック2,700m（90セル）で複数ブロックに散らばるよう、30セル間隔の列に置く。
CELL_IDS = make_cell_id(np.zeros(N_CELLS, dtype=np.int64), np.arange(N_CELLS) * 30)


def _satellite_only_dataframe() -> pd.DataFrame:
    """全行が Satellite Only の有効条件を満たす合成データセット。"""
    rng = np.random.default_rng(seed=1)
    return pd.DataFrame(
        {
            CELL_ID_COLUMN: CELL_IDS,
            "lon": 0.0,
            "lat": 0.0,
            "NDVI": rng.normal(0.4, 0.05, N_CELLS),
            "NDBI": rng.normal(-0.1, 0.05, N_CELLS),
            "NDWI": rng.normal(0.2, 0.05, N_CELLS),
            "LST": rng.normal(35.0, 1.0, N_CELLS),
            IN_ANALYSIS_AREA_COLUMN: 1,
            LST_VALID_RATIO_COLUMN: 0.9,
        }
    )


def _limited_dataframe(satellite: pd.DataFrame) -> pd.DataFrame:
    """全行が Limited（人口3版）の有効条件を満たす合成データ（LST・NDVI・NDBI は引数と同じ）。"""
    rng = np.random.default_rng(seed=2)
    dataframe = satellite[[CELL_ID_COLUMN, "lon", "lat", "LST", "NDVI", "NDBI", "NDWI"]].copy()
    for column in rq3_limited.resolve_filter_columns():
        if column not in dataframe.columns:
            dataframe[column] = rng.uniform(0.01, 0.5, N_CELLS)
    for column in rq3_limited.ALL_CANDIDATE_FEATURE_COLUMNS:
        if column not in dataframe.columns:
            dataframe[column] = rng.uniform(1.0, 10.0, N_CELLS)
    for column in rq3_limited.resolve_auxiliary_mask_columns(
        ["worldpop2020", "landscan2020", "landscan2023"]
    ):
        dataframe[column] = 1
    dataframe[IN_ANALYSIS_AREA_COLUMN] = 1
    dataframe[LST_VALID_RATIO_COLUMN] = 0.9
    dataframe[rq3_limited.VALID_GIS_MASK_COLUMN] = 1
    return dataframe
