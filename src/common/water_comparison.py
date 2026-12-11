"""水域データの比較で使う定数と、正準グリッドへの集計。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
from pyproj import CRS

from src.analysis.urban_params.canonical_grid import (
    CanonicalGridSpec,
    build_canonical_grid,
    split_cell_id,
)
from src.analysis.urban_params.config import ANALYSIS_EXTENT_LAYER_KEY, CITY_CONFIG
from src.analysis.urban_params.grid import GridSpec
from src.analysis.urban_params.io import bbox_from_layer, get_layer_resource
from src.analysis.urban_params.params.raster import aggregate_class_fractions_to_grid
from src.analysis.urban_params.tables import build_aligned_grid
from src.common.config import PRIMARY_OBSERVATION_ID, PROJECT_ROOT
from src.common.jrc_gsw_bands import (
    BAND_DEFINITIONS as JRC_BAND_DEFINITIONS,
)
from src.common.lulc_classes import build_class_lookup

# 来歴で生成スクリプトと既定の監視パス（`src/common/` 等）に加えて監視するコード。
# 集約（`LULC_WATER_COV` と同じ関数・グリッドの作り方）は `src/common/` の外にあり、変わると
# 比較結果が変わるため陳腐化として検出する。一致度の指標は `mask_agreement.py` などにある。
# κ 係数と JRC のバンド定義は `src/common/` にあるが、同じ値を扱うスクリプトも見逃しを
# 避ける側で監視する。
WATCH_PATHS: tuple[str, ...] = (
    "src/analysis/mask_agreement.py",
    "src/analysis/compare_lulc_esri_glc.py",
    "src/analysis/urban_params/params/raster.py",
    "src/analysis/urban_params/params/lulc.py",
    "src/analysis/urban_params/tables.py",
    "src/analysis/urban_params/grid.py",
    "src/analysis/urban_params/io.py",
    "src/analysis/urban_params/config.py",
    "src/preprocessing/fetch_jrc_gsw_hanoi.py",
)


DEFAULT_DATASET_PATH = (
    PROJECT_ROOT
    / "data"
    / "output"
    / "datasets"
    / f"dataset_limited_{PRIMARY_OBSERVATION_ID}_hanoi_30m.gpkg"
)


DEFAULT_JRC_PATH = (
    PROJECT_ROOT / "data" / "gis" / "water" / "jrc_gsw" / "jrc_gsw_hanoi_y2021_m202109.tif"
)


CITY = "hanoi"


CELL_ID_COLUMN = "cell_id"


DATASET_WATER_COLUMN = "LULC_WATER_COV"


# 正準グリッドの解像度（m）。fine 解像度は build_aligned_grid() の引数として要るだけで、
# 面積率の集約は coarse グリッドへ直接行われる（LULC パイプラインと同じ）
COARSE_RES_M = 30.0


FINE_RES_M = 10.0


# セルを有効とみなす有効画素率の下限。月次の雲欠測などで一部しか観測されていないセルを、
# 少数画素だけで水域判定しないための規則（セルの過半が観測されていること）
MIN_VALID_RATIO = 0.5


# セルを水域とみなす水域面積率の下限（セルの過半が水域）
WATER_FRACTION_THRESHOLD = 0.5


# 二値化の引き当て表で使うクラス ID（集約関数へ渡すための便宜上の値）
BINARY_WATER = 1


BINARY_OTHER = 2


# JRC GeoTIFF のバンド番号（取得スクリプトのバンド定義の順）
JRC_BAND_INDEX = {band.name: index for index, band in enumerate(JRC_BAND_DEFINITIONS, start=1)}


def build_roi_canonical_grid(city: str = CITY) -> tuple[CanonicalGridSpec, Path]:
    """データセットの生成時と同じ手順で、ROI を覆う 30m 正準グリッドを作る。

    集約（`Resampling.average` による再投影）の結果は、集約先の格子の範囲によってわずかに
    変わりうる。`LULC_WATER_COV` と同じ値を得るため、範囲は `urban_params.run` と同じく
    ROI レイヤの BBox から決める（対象セルの範囲から決めない）。

    Args:
        city: `CITY_CONFIG` の都市キー。

    Returns:
        (正準グリッドの仕様, ROI レイヤのパス)。
    """
    city_config = CITY_CONFIG[city]
    analysis_crs = CRS.from_epsg(int(city_config["analysis_epsg"]))
    roi_resource = get_layer_resource(city_config, ANALYSIS_EXTENT_LAYER_KEY, analysis_crs)
    roi_bbox = bbox_from_layer(roi_resource, analysis_crs)
    return build_canonical_grid(roi_bbox, analysis_crs, COARSE_RES_M), roi_resource.path


def locate_cells(
    cell_ids: np.ndarray, canonical_spec: CanonicalGridSpec
) -> tuple[GridSpec, np.ndarray]:
    """集約用の GridSpec と、各セルの 2 次元配列上の位置（平坦化インデックス）を求める。

    正準グリッドの `row` は北向きが正であり、ラスタ配列の行（北から南へ増える）とは向きが逆
    である。そのため配列上の行は `row_max - row` になる（`tables.build_param_table` と同じ対応）。

    Args:
        cell_ids: 対象セルの `cell_id`（1 次元）。
        canonical_spec: 正準グリッドの仕様。

    Returns:
        (集約用の GridSpec, 各セルの平坦化インデックス)。

    Raises:
        ValueError: 正準グリッドの範囲外を指す `cell_id` がある場合（データセットと
            グリッドの取り違え）。
    """
    grid_spec = build_aligned_grid(canonical_spec, FINE_RES_M)
    rows, cols = split_cell_id(np.asarray(cell_ids, dtype=np.int64))
    row_offsets = canonical_spec.row_max - np.asarray(rows, dtype=np.int64)
    col_offsets = np.asarray(cols, dtype=np.int64) - canonical_spec.col_min
    out_of_range = (
        (row_offsets < 0)
        | (row_offsets >= canonical_spec.n_rows)
        | (col_offsets < 0)
        | (col_offsets >= canonical_spec.n_cols)
    )
    if bool(out_of_range.any()):
        raise ValueError(
            f"正準グリッドの範囲外を指す cell_id が {int(out_of_range.sum())} 件あります"
            f"（例: {np.asarray(cell_ids)[out_of_range][:5].tolist()}）。"
        )
    return grid_spec, row_offsets * canonical_spec.n_cols + col_offsets


def build_binary_lookup(water_values: Sequence[int], other_values: Sequence[int]) -> np.ndarray:
    """画素値 → 水域／非水域の引き当て表を作る。どちらにも無い値は無効になる。

    Args:
        water_values: 水域とみなす画素値。
        other_values: 非水域とみなす画素値。

    Returns:
        引き当て表（`BINARY_WATER`・`BINARY_OTHER`・無効 0）。

    Raises:
        ValueError: 同じ値が水域と非水域の両方に含まれる場合。
    """
    overlap = sorted(set(water_values) & set(other_values))
    if overlap:
        raise ValueError(f"水域と非水域の両方に含まれる値があります: {overlap}")
    mapping = {int(value): BINARY_WATER for value in water_values}
    mapping.update({int(value): BINARY_OTHER for value in other_values})
    return build_class_lookup(mapping)


def build_occurrence_lookup(threshold: int) -> np.ndarray:
    """Occurrence（0〜100%）を「閾値以上を水域」とする引き当て表を作る。

    Args:
        threshold: 水域とみなす出現頻度の下限（%）。

    Returns:
        引き当て表。

    Raises:
        ValueError: 閾値が 1〜100 の範囲外の場合（0 以下は全画素が水域になる）。
    """
    if not 1 <= threshold <= 100:
        raise ValueError(f"Occurrence の閾値は 1〜100 で指定してください: {threshold}")
    return build_binary_lookup(range(threshold, 101), range(0, threshold))


def aggregate_binary_water(
    raster_path: Path,
    band_index: int,
    lookup: np.ndarray,
    grid_spec: GridSpec,
    flat_indices: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """二値化したラスタをセル内の水域面積率へ集約し、対象セルの値を取り出す。

    Args:
        raster_path: 入力ラスタ。
        band_index: バンド番号（1 始まり）。
        lookup: 画素値 → 水域／非水域の引き当て表。
        grid_spec: 集約先のグリッド。
        flat_indices: 対象セルの平坦化インデックス。

    Returns:
        (水域面積率, 有効画素率)。いずれも対象セル順の 1 次元配列。面積率は有効画素が無いと NaN。
    """
    fractions, valid_ratio = aggregate_class_fractions_to_grid(
        raster_path, grid_spec, band_index, lookup, [BINARY_WATER, BINARY_OTHER], "水域"
    )
    return fractions[BINARY_WATER].ravel()[flat_indices], valid_ratio.ravel()[flat_indices]


def binarize_fraction(
    fraction: np.ndarray,
    valid_ratio: np.ndarray,
    water_threshold: float = WATER_FRACTION_THRESHOLD,
    min_valid_ratio: float = MIN_VALID_RATIO,
) -> tuple[np.ndarray, np.ndarray]:
    """水域面積率を、セル単位の水域判定（水域・有効）へ変換する。

    Args:
        fraction: 水域面積率（NaN は有効画素なし）。
        valid_ratio: 有効画素率。
        water_threshold: 水域とみなす面積率の下限。
        min_valid_ratio: 有効とみなす有効画素率の下限。

    Returns:
        (水域セル, 有効セル)。無効セルの水域は False。
    """
    valid = (valid_ratio >= min_valid_ratio) & ~np.isnan(fraction)
    water = valid & (np.nan_to_num(fraction, nan=0.0) >= water_threshold)
    return water, valid
