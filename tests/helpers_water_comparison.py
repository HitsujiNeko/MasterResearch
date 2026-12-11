"""水域の比較のテストで共有する補助定義。"""

from __future__ import annotations

import numpy as np
from pyproj import CRS

from src.analysis.urban_params.canonical_grid import (
    CanonicalGridSpec,
    build_canonical_grid,
    make_cell_id,
)
from src.common.geo_metadata import BBox

ANALYSIS_CRS = CRS.from_epsg(5897)


# ハノイ付近の正準グリッドの行・列（EPSG:5897 で x ≈ 585km、y ≈ 2,325km）
BASE_ROW = 77_500


BASE_COL = 19_500


def _two_by_two_spec() -> CanonicalGridSpec:
    """2x2 セル（row 77,500〜77,501・col 19,500〜19,501）の正準グリッドを作る。"""
    bbox = BBox(
        minx=BASE_COL * 30.0,
        miny=BASE_ROW * 30.0,
        maxx=(BASE_COL + 2) * 30.0,
        maxy=(BASE_ROW + 2) * 30.0,
    )
    return build_canonical_grid(bbox, ANALYSIS_CRS, 30.0)


def _cells_two_by_two() -> np.ndarray:
    """2x2 セル（row 77,500〜77,501・col 19,500〜19,501）の cell_id を返す。"""
    return np.array(
        [
            make_cell_id(BASE_ROW + 1, BASE_COL),  # 北西
            make_cell_id(BASE_ROW + 1, BASE_COL + 1),  # 北東
            make_cell_id(BASE_ROW, BASE_COL),  # 南西
            make_cell_id(BASE_ROW, BASE_COL + 1),  # 南東
        ],
        dtype=np.int64,
    )
