"""建物の有無（BUILD_EXISTS）の判定の見逃しの診断と、建物の有無の 3 構成の比較。

`BUILD_EXISTS`（`BUILD_COV > 0 OR BUILD_DEN > 0`。`src.common.rq3_limited` が分析時に
導出する）は、建物高さの0補完の条件の否定である。0補完した建物高さ 0 m には「建物が
無い」ことと「低い建物」が混ざるため、`BUILD_H_MEAN` の寄与を「建物の有無」と「高さ」に
分けて読む。本スクリプトは、分析ラン（`src.analysis.analysis_rq3_limited`）の前後の
2 つの集計を受け持つ。

1. `diagnose-misses`:
   分析用データセット（10 m 版・5 m 版など。`--dataset {ラベル} {パス}` で繰り返す）の
   `BUILD_EXISTS` を、GBA の建物フットプリントがセルにかかる面積と突き合わせる。
   建物ごとに外接矩形が重なるセルを候補にし、shapely で建物とセルの交差面積を求めて
   セルごとに合計する（建物同士の重なりは二重に数える）。交差面積が閾値
   （既定 0.01 m²）を超えるのに `BUILD_EXISTS = 0` のセルを「見逃し」、交差面積が 0 なのに
   `BUILD_EXISTS = 1` のセルを「誤検出」と数える。集計範囲は ROI の全セルと、主結果の
   有効母集団（`build_valid_population`）の 2 つとする。
2. `compare-runs`:
   同じデータセットで回したベースライン（`--building-existence none`）・フラグ投入
   （`flag`）・層別（`stratify`）の 3 ランの results.json を並べる。ベースラインと
   フラグ投入は同じ評価セル・同じ fold で回すため、fold ごとの対応のある差と補正 t 区間
   （`src.common.cv_paired_comparison`）を求める。層別は母集団が違う（建物があるセル
   だけから抽出する）ため、差の区間は求めず値を並べる。変数の寄与（RF 重要度・
   Permutation 重要度・平均絶対 SHAP・標準化係数）と VIF は 3 構成を縦長の表に並べる
   （フラグ投入は変数が 1 つ多いため、`src.common.run_comparison.compare_importance` の
   同じ変数集合の前提を使わない）。

使い方（プロジェクトルートで実行）:

    python -m src.analysis.building_existence_separation diagnose-misses \
        --dataset fine10 {10 m 版のデータセット} --dataset fine5 {5 m 版のデータセット} \
        --output-dir {出力先}
    python -m src.analysis.building_existence_separation compare-runs \
        --baseline {none の results.json} --flag {flag の results.json} \
        --stratify {stratify の results.json} --output-dir {出力先}
"""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import CRS

from src.analysis.building_sensitivity_helpers import (
    BUILDING_FEATURE_PREFIX,
    extract_polygons,
    summarize_feature_group_share,
    to_absolute,
)
from src.analysis.urban_params.canonical_grid import (
    GRID_ORIGIN_X_M,
    GRID_ORIGIN_Y_M,
    make_cell_id,
    snap_origin,
)
from src.analysis.urban_params.config import CITY_CONFIG
from src.analysis.urban_params.io import get_layer_resource
from src.common import rq3_limited as limited
from src.common.analysis_dataset import ANALYSIS_AREA_ROI
from src.common.analysis_runs import validate_scale_matches_dataset
from src.common.cv_paired_comparison import (
    compute_fold_differences,
    summarize_metric_differences,
)
from src.common.evaluation_results import resolve_recorded_path, validate_same_evaluation
from src.common.log_setup import configure_logging
from src.common.paths import resolve_existing_path, to_project_relative_string
from src.common.rq3_defaults import DEFAULT_LST_VALID_RATIO_THRESHOLD, DEFAULT_SCALE_M
from src.common.run_comparison import (
    IMPORTANCE_FAMILIES,
    RANDOM_SPLIT_METRICS,
    RANDOM_SPLIT_MODELS,
    SPATIAL_CV_METRICS,
    get_nested,
    rank_features,
)
from src.common.summary import build_provenance, save_summary

logger = logging.getLogger(__name__)

SCRIPT_NAME = "src.analysis.building_existence_separation"
CITY = "hanoi"
BUILDING_LAYER_KEY = "open_buildings"
CELL_ID_COLUMN = "cell_id"
FOOTPRINT_AREA_COLUMN = "footprint_area_m2"

# 見逃しとみなす交差面積の下限（m²）。浮動小数の誤差で生じる極小の交差を除く
DEFAULT_MIN_OVERLAP_AREA_M2 = 0.01
# 交差面積を求める建物の件数（1 回あたり）。候補セルの数に比例してメモリを使う
DEFAULT_CHUNK_SIZE = 200_000
# 見逃しセルの建物面積の分位点
MISS_AREA_QUANTILES: tuple[float, ...] = (0.1, 0.25, 0.5, 0.75, 0.9)

SCOPE_ROI = "roi_all"
SCOPE_POPULATION = "valid_population"

# 3 構成の役割と、results.json に記録されるべき構成の値
CONFIGURATION_MODES: dict[str, str] = {
    "baseline": limited.BUILDING_EXISTENCE_MODE_NONE,
    "flag": limited.BUILDING_EXISTENCE_MODE_FLAG,
    "stratify": limited.BUILDING_EXISTENCE_MODE_STRATIFY,
}
# 3 構成でそろっている必要がある実行条件（結果 JSON の最上位の項目）
RUN_CONDITION_KEYS: tuple[str, ...] = (
    "scenario",
    "dataset_path",
    "variable_set",
    "building_height_mode",
    "water_index_mode",
    "population_sources",
    "lst_valid_ratio_threshold",
    "require_valid_gis_mask",
    "analysis_area",
)
# 3 構成でそろっている必要がある実行パラメータ（結果 JSON の run_parameters）
RUN_PARAMETER_KEYS: tuple[str, ...] = (
    "random_state",
    "rf_trees",
    "requested_sample_size",
    "scale_m",
    "random_split_test_fraction",
    "rf_min_samples_leaf",
    "permutation_n_repeats",
    "requested_shap_sample_size",
    "requested_shap_background_size",
)
# 3 構成でそろっている必要がある空間 CV の設定（結果 JSON の中の位置）。層別は評価セルを
# 使わないため、分割数・ブロックサイズの一致はここで確かめる
SPATIAL_CV_KEYS: tuple[tuple[str, ...], ...] = (
    ("spatial_cv", "cv_splits"),
    ("spatial_cv", "block_definition", "block_size_m"),
)
# VIF の危険水準（limited_analysis_multicollinearity.md の判定基準と同じ値）
VIF_DANGER_THRESHOLD = 10.0
DIFFERENCE_DIRECTION = "フラグ投入 − ベースライン"

# 来歴の監視対象に加えるコード。有効母集団と BUILD_EXISTS の定義は rq3_limited にあり、
# 建物の変数の SHAP の割合・ポリゴンの取り出しは共有モジュールにある
EXTRA_WATCH_PATHS: tuple[str, ...] = (
    "src/common/rq3_limited.py",
    "src/analysis/building_sensitivity_helpers.py",
)


# ---------------------------------------------------------------------------
# diagnose-misses: 判定の見逃しの診断
# ---------------------------------------------------------------------------


def enumerate_candidate_cells(
    bounds: np.ndarray, res_m: float, origin_x: float, origin_y: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """建物の外接矩形が重なるセル（行・列）を、建物ごとにすべて列挙する。

    正準グリッドの `row`・`col` は原点からの絶対インデックスで、`row` は北向きを正とする
    （`src.analysis.urban_params.canonical_grid`）。外接矩形の辺がセルの境界にちょうど
    乗る場合は隣のセルも候補に入るが、交差面積が 0 になり後段で除かれる。

    Args:
        bounds: 建物の外接矩形（`shapely.bounds` の戻り値。形は (n, 4)）。
        res_m: セルの一辺（m）。
        origin_x: グリッド原点の X 座標。
        origin_y: グリッド原点の Y 座標。

    Returns:
        tuple[np.ndarray, np.ndarray, np.ndarray]: 候補ごとの建物の位置・行・列
            （同じ長さの 1 次元配列）。
    """
    bounds = np.asarray(bounds, dtype=np.float64).reshape(-1, 4)
    col_start = np.floor((bounds[:, 0] - origin_x) / res_m).astype(np.int64)
    col_end = np.floor((bounds[:, 2] - origin_x) / res_m).astype(np.int64)
    row_start = np.floor((bounds[:, 1] - origin_y) / res_m).astype(np.int64)
    row_end = np.floor((bounds[:, 3] - origin_y) / res_m).astype(np.int64)
    n_cols = col_end - col_start + 1
    counts = n_cols * (row_end - row_start + 1)

    building_index = np.repeat(np.arange(bounds.shape[0]), counts)
    # 建物ごとの候補の通し番号（0 始まり）から、行・列のずれを求める
    starts = np.repeat(np.cumsum(counts) - counts, counts)
    offset = np.arange(int(counts.sum())) - starts
    cols = col_start[building_index] + offset % n_cols[building_index]
    rows = row_start[building_index] + offset // n_cols[building_index]
    return building_index, rows, cols


def compute_cell_footprint_area(
    polygons: np.ndarray, res_m: float, origin_x: float, origin_y: float
) -> pd.DataFrame:
    """建物とセルの交差面積を求め、セルごとに合計する（建物同士の重なりは二重に数える）。

    候補セルが 1 つだけの建物（外接矩形がセルに収まる建物）は、交差面積が建物の面積に
    等しいため交差の計算を省く。

    Args:
        polygons: 建物のポリゴン（解析用 CRS に投影済み。`extract_polygons` の戻り値）。
        res_m: セルの一辺（m）。
        origin_x: グリッド原点の X 座標。
        origin_y: グリッド原点の Y 座標。

    Returns:
        pd.DataFrame: `cell_id`・`footprint_area_m2`（交差面積が正のセルだけ。`cell_id` 順）。
    """
    polygons = np.asarray(polygons, dtype=object)
    if polygons.size == 0:
        return pd.DataFrame({CELL_ID_COLUMN: [], FOOTPRINT_AREA_COLUMN: []}).astype(
            {CELL_ID_COLUMN: np.int64, FOOTPRINT_AREA_COLUMN: np.float64}
        )
    building_index, rows, cols = enumerate_candidate_cells(
        shapely.bounds(polygons), res_m, origin_x, origin_y
    )
    candidate_counts = np.bincount(building_index, minlength=polygons.size)
    single = candidate_counts[building_index] == 1

    areas = np.empty(building_index.size, dtype=np.float64)
    areas[single] = shapely.area(polygons[building_index[single]])
    multi = ~single
    if multi.any():
        min_x = origin_x + cols[multi] * res_m
        min_y = origin_y + rows[multi] * res_m
        cells = shapely.box(min_x, min_y, min_x + res_m, min_y + res_m)
        areas[multi] = shapely.area(shapely.intersection(polygons[building_index[multi]], cells))

    positive = areas > 0
    frame = pd.DataFrame(
        {
            CELL_ID_COLUMN: make_cell_id(rows[positive], cols[positive]),
            FOOTPRINT_AREA_COLUMN: areas[positive],
        }
    )
    return frame.groupby(CELL_ID_COLUMN, as_index=False, sort=True)[FOOTPRINT_AREA_COLUMN].sum()


def accumulate_footprint_area(
    polygons: np.ndarray,
    res_m: float,
    origin_x: float,
    origin_y: float,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> pd.DataFrame:
    """建物を `chunk_size` 件ずつに分けて交差面積を求め、セルごとに合計する。

    Args:
        polygons: 建物のポリゴン（解析用 CRS に投影済み）。
        res_m: セルの一辺（m）。
        origin_x: グリッド原点の X 座標。
        origin_y: グリッド原点の Y 座標。
        chunk_size: 1 回に扱う建物の件数。

    Returns:
        pd.DataFrame: `cell_id`・`footprint_area_m2`（交差面積が正のセルだけ）。

    Raises:
        ValueError: `chunk_size` が正でない場合。
    """
    if chunk_size <= 0:
        raise ValueError(f"chunk_size は正の整数にしてください: {chunk_size}")
    parts = []
    for start in range(0, len(polygons), chunk_size):
        parts.append(
            compute_cell_footprint_area(
                polygons[start : start + chunk_size], res_m, origin_x, origin_y
            )
        )
        logger.info(
            "交差面積: %d / %d 件の建物を処理しました。",
            min(start + chunk_size, len(polygons)),
            len(polygons),
        )
    if not parts:
        return compute_cell_footprint_area(np.array([], dtype=object), res_m, origin_x, origin_y)
    combined = pd.concat(parts, ignore_index=True)
    return combined.groupby(CELL_ID_COLUMN, as_index=False, sort=True)[FOOTPRINT_AREA_COLUMN].sum()


def read_building_polygons(analysis_crs: CRS) -> tuple[np.ndarray, dict[str, Any]]:
    """GBA の建物レイヤを読み、解析用 CRS に投影したポリゴンを返す。

    Args:
        analysis_crs: 解析用 CRS（EPSG:5897）。

    Returns:
        tuple[np.ndarray, dict[str, Any]]: ポリゴンの配列（マルチポリゴンは構成ポリゴンに
            分ける）と、入力の記録（パス・建物の件数・ポリゴンの数）。
    """
    resource = get_layer_resource(CITY_CONFIG[CITY], BUILDING_LAYER_KEY, analysis_crs)
    logger.info("建物レイヤを読み込みます: %s", resource.path)
    frame = gpd.read_file(resource.path, layer=resource.layer_name, columns=[])
    frame = frame.set_crs(resource.source_crs, allow_override=True)
    projected = frame.geometry.to_crs(analysis_crs).to_numpy()
    polygons = extract_polygons(projected)
    record = {
        "path": to_project_relative_string(resource.path),
        "layer": resource.layer_name,
        "n_features": int(len(frame)),
        "n_polygons": int(polygons.size),
    }
    logger.info("建物 %d 件（ポリゴン %d 個）を読み込みました。", len(frame), polygons.size)
    return polygons, record


def _quantile_summary(values: pd.Series, quantiles: Sequence[float]) -> dict[str, float | None]:
    """平均・分位点・最大を辞書にする（値が無ければ None）。

    Args:
        values: 集計する値。
        quantiles: 求める分位点（0〜1）。

    Returns:
        dict[str, float | None]: `mean`・`q{百分位}`・`max`。
    """
    keys = ["mean", *(f"q{round(q * 100)}" for q in quantiles), "max"]
    if values.empty:
        return dict.fromkeys(keys)
    summary: dict[str, float | None] = {"mean": float(values.mean())}
    for quantile, value in values.quantile(list(quantiles)).items():
        summary[f"q{round(quantile * 100)}"] = float(value)
    summary["max"] = float(values.max())
    return summary


def classify_building_existence(
    cells: pd.DataFrame,
    footprint: pd.DataFrame,
    min_overlap_area_m2: float,
    cell_area_m2: float,
) -> dict[str, Any]:
    """セルの `BUILD_EXISTS` と建物フットプリントの交差面積を突き合わせて数える。

    Args:
        cells: 集計するセル（`cell_id`・`BUILD_COV`・`BUILD_DEN`）。
        footprint: `accumulate_footprint_area` の戻り値。
        min_overlap_area_m2: 見逃しとみなす交差面積の下限（m²。この値を超えると見逃し）。
        cell_area_m2: セルの面積（m²）。見逃しセルの建物面積の割合に使う。

    Returns:
        dict[str, Any]: セル数・`BUILD_EXISTS` の内訳・フットプリントがかかるセル数・
            誤検出・見逃しの数と、見逃しセルの建物面積の分布。
    """
    coverage = cells[limited.BUILD_COVERAGE_COLUMN]
    density = cells[limited.BUILD_DENSITY_COLUMN]
    exists = limited.compute_building_existence(cells)
    determined = exists.notna()
    area = (
        cells[[CELL_ID_COLUMN]]
        .merge(footprint, on=CELL_ID_COLUMN, how="left")[FOOTPRINT_AREA_COLUMN]
        .fillna(0.0)
        .to_numpy()
    )
    area = pd.Series(area, index=cells.index)
    has_building = determined & (exists == 1.0)
    no_building = determined & (exists == 0.0)
    missed = no_building & (area > min_overlap_area_m2)
    miss_area = area[missed]
    no_building_count = int(no_building.sum())
    return {
        "cell_count": int(len(cells)),
        "undetermined_cell_count": int((~determined).sum()),
        "exists_cell_count": int(has_building.sum()),
        "coverage_and_density_positive": int((has_building & (coverage > 0) & (density > 0)).sum()),
        "coverage_positive_density_zero": int(
            (has_building & (coverage > 0) & (density == 0)).sum()
        ),
        "coverage_zero_density_positive": int(
            (has_building & (coverage == 0) & (density > 0)).sum()
        ),
        "no_building_cell_count": no_building_count,
        "footprint_cell_count": int((area > 0).sum()),
        "footprint_cell_count_above_min_area": int((area > min_overlap_area_m2).sum()),
        "false_positive_count": int((has_building & (area == 0)).sum()),
        "miss_count": int(missed.sum()),
        "miss_share_of_no_building": (
            float(missed.sum()) / no_building_count if no_building_count else None
        ),
        "tiny_overlap_count": int((no_building & (area > 0) & (area <= min_overlap_area_m2)).sum()),
        "miss_area_m2": _quantile_summary(miss_area, MISS_AREA_QUANTILES),
        "miss_area_share_of_cell": _quantile_summary(miss_area / cell_area_m2, MISS_AREA_QUANTILES),
    }


def load_scope_cells(dataset_path: Path) -> dict[str, pd.DataFrame]:
    """データセットから、ROI の全セルと主結果の有効母集団のセルを読む。

    有効母集団は主結果のランと同じ定義（`build_valid_population`・人口 WorldPop2020・
    分析対象範囲 roi・`LST_VALID_RATIO` の既定の下限）で求める。

    Args:
        dataset_path: 分析用データセット。

    Returns:
        dict[str, pd.DataFrame]: 範囲 -> `cell_id`・`BUILD_COV`・`BUILD_DEN` のセル。
    """
    columns = [CELL_ID_COLUMN, limited.BUILD_COVERAGE_COLUMN, limited.BUILD_DENSITY_COLUMN]
    sources = list(limited.DEFAULT_POPULATION_SOURCES)
    dataframe = limited.load_scenario_dataset(dataset_path, sources, ANALYSIS_AREA_ROI)
    population = limited.build_valid_population(
        dataframe,
        filter_columns=limited.resolve_filter_columns(),
        lst_valid_ratio_threshold=DEFAULT_LST_VALID_RATIO_THRESHOLD,
        required_mask_columns=limited.resolve_required_mask_columns(sources, ANALYSIS_AREA_ROI),
    ).population
    return {
        SCOPE_ROI: dataframe[columns].reset_index(drop=True),
        SCOPE_POPULATION: population[columns].reset_index(drop=True),
    }


def run_diagnose_misses(
    datasets: dict[str, Path],
    output_dir: Path,
    scale: int = DEFAULT_SCALE_M,
    min_overlap_area_m2: float = DEFAULT_MIN_OVERLAP_AREA_M2,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> Path:
    """データセットごとに判定の見逃しを数え、結果を保存する。

    建物フットプリントの交差面積はデータセットに依らない（同じ建物・同じグリッド）ため、
    1 回だけ求めて全データセットに使う。

    Args:
        datasets: ラベル -> 分析用データセットのパス。
        output_dir: 出力先ディレクトリ。
        scale: セルの一辺（m）。データセットのファイル名の解像度と一致する必要がある。
        min_overlap_area_m2: 見逃しとみなす交差面積の下限（m²）。
        chunk_size: 交差面積を 1 回に求める建物の件数。

    Returns:
        Path: 結果 JSON のパス。

    Raises:
        ValueError: データセットが無い場合、またはファイル名の解像度が `scale` と違う場合。
    """
    if not datasets:
        raise ValueError("データセットを 1 つ以上指定してください。")
    dataset_paths = {label: resolve_existing_path(path) for label, path in datasets.items()}
    for path in dataset_paths.values():
        validate_scale_matches_dataset(path, scale)
    output_root = to_absolute(output_dir)
    output_root.mkdir(parents=True, exist_ok=True)

    analysis_crs = CRS.from_epsg(int(CITY_CONFIG[CITY]["analysis_epsg"]))
    origin_x = snap_origin(GRID_ORIGIN_X_M)
    origin_y = snap_origin(GRID_ORIGIN_Y_M)
    polygons, building_record = read_building_polygons(analysis_crs)
    footprint = accumulate_footprint_area(polygons, float(scale), origin_x, origin_y, chunk_size)
    cell_area_m2 = float(scale) ** 2

    summaries: dict[str, Any] = {}
    rows = []
    for label, path in dataset_paths.items():
        logger.info("データセット %s を集計します: %s", label, path)
        scope_cells = load_scope_cells(path)
        summaries[label] = {"dataset_path": to_project_relative_string(path)}
        for scope, cells in scope_cells.items():
            summary = classify_building_existence(
                cells, footprint, min_overlap_area_m2, cell_area_m2
            )
            summaries[label][scope] = summary
            flat = {key: value for key, value in summary.items() if not isinstance(value, dict)}
            rows.append({"dataset": label, "scope": scope, **flat})

    table_path = output_root / "building_existence_misses.csv"
    pd.DataFrame(rows).to_csv(table_path, index=False, encoding="utf-8")
    building_path = to_absolute(Path(building_record["path"]))
    result = {
        "description": (
            "BUILD_EXISTS（BUILD_COV > 0 OR BUILD_DEN > 0）と、GBA の建物フットプリントが"
            "セルにかかる面積（建物とセルの交差面積の合計。建物同士の重なりは二重に数える）の"
            "突き合わせ。"
        ),
        "definitions": {
            "footprint_cell_count": "交差面積が 0 を超えるセル",
            "false_positive_count": "BUILD_EXISTS = 1 で交差面積が 0 のセル",
            "miss_count": "BUILD_EXISTS = 0 で交差面積が min_overlap_area_m2 を超えるセル",
            "tiny_overlap_count": "BUILD_EXISTS = 0 で交差面積が 0 より大きく下限以下のセル",
            SCOPE_ROI: "データセットの全セル（ROI）",
            SCOPE_POPULATION: (
                "主結果の有効母集団（build_valid_population・WorldPop2020・roi・"
                f"LST_VALID_RATIO >= {DEFAULT_LST_VALID_RATIO_THRESHOLD}）"
            ),
        },
        "scale_m": scale,
        "crs": analysis_crs.to_string(),
        "min_overlap_area_m2": min_overlap_area_m2,
        "buildings": {**building_record, "footprint_cells_total": int(len(footprint))},
        "datasets": summaries,
        "outputs": {"misses_csv": to_project_relative_string(table_path)},
        "provenance": build_provenance(
            SCRIPT_NAME,
            [*dataset_paths.values(), building_path],
            extra_watch_paths=EXTRA_WATCH_PATHS,
        ),
    }
    result_path = output_root / "building_existence_misses_results.json"
    save_summary(result, result_path)
    return result_path


# ---------------------------------------------------------------------------
# compare-runs: 3 構成の比較
# ---------------------------------------------------------------------------


def _lookup_required(result: dict[str, Any], keys: Sequence[str], role: str) -> Any:
    """結果 JSON から入れ子の項目を取り出す。項目が無ければ止める。

    3 構成のすべてで項目が無いと、値がすべて None 同士になり一致の検査を素通りする
    ため、無いこと自体を誤りとして扱う。

    Args:
        result: results.json の辞書。
        keys: 取り出すキーの並び。
        role: 役割（エラーの文面に使う）。

    Returns:
        Any: 取り出した値。

    Raises:
        ValueError: 項目が無い場合。
    """
    try:
        return get_nested(result, keys)
    except KeyError as error:
        raise ValueError(
            f"{role} の結果に {'.'.join(keys)} がありません（古い形式の結果の可能性）"
        ) from error


def load_configuration_results(paths: dict[str, Path]) -> dict[str, dict[str, Any]]:
    """3 構成の results.json を読み、同じ条件で回した組であることを確かめる。

    Args:
        paths: 役割（`CONFIGURATION_MODES` のキー）-> results.json のパス。

    Returns:
        dict[str, dict[str, Any]]: 役割 -> results.json の辞書。

    Raises:
        ValueError: 役割が揃っていない、記録された構成が役割と違う、実行条件
            （`RUN_CONDITION_KEYS`・`RUN_PARAMETER_KEYS`・`SPATIAL_CV_KEYS`）が記録されて
            いない・揃っていない、各ランの説明変数が要求した列から分散0で除いた列を
            除いたものと合わない、フラグ投入の要求した列がベースラインに `BUILD_EXISTS` を
            足したものでない、または層別の要求した列がベースラインと違う場合。
    """
    if set(paths) != set(CONFIGURATION_MODES):
        raise ValueError(f"3 構成の結果が揃っていません: {sorted(paths)}")
    results = {
        role: json.loads(resolve_existing_path(path).read_text(encoding="utf-8"))
        for role, path in paths.items()
    }
    for role, mode in CONFIGURATION_MODES.items():
        recorded = results[role].get("building_existence_mode")
        if recorded != mode:
            raise ValueError(f"{role} の結果の構成が {mode} ではありません: {recorded}")
    condition_paths = [
        *((key,) for key in RUN_CONDITION_KEYS),
        *(("run_parameters", key) for key in RUN_PARAMETER_KEYS),
        *SPATIAL_CV_KEYS,
    ]
    for keys in condition_paths:
        values = {role: _lookup_required(results[role], keys, role) for role in results}
        if len({json.dumps(value, sort_keys=True) for value in values.values()}) != 1:
            raise ValueError(f"3 構成の {'.'.join(keys)} が揃っていません: {values}")

    # 分散0の列はランごとの標本で除かれる（層別は建物ありセルだけなので、ほかと除く列が
    # 違いうる）。構成どうしは要求した列で比べ、使った列は各ランの中で確かめる
    requested = {role: _validated_requested_features(results[role], role) for role in results}
    baseline_requested = requested["baseline"]
    flag_requested = requested["flag"]
    if (
        [name for name in flag_requested if name != limited.BUILD_EXISTS_COLUMN]
        != baseline_requested
        or limited.BUILD_EXISTS_COLUMN not in flag_requested
        or limited.BUILD_EXISTS_COLUMN in baseline_requested
    ):
        raise ValueError(
            "フラグ投入の要求した説明変数が、ベースラインに BUILD_EXISTS を足したものに"
            f"なっていません: {flag_requested} / {baseline_requested}"
        )
    if requested["stratify"] != baseline_requested:
        raise ValueError(
            "層別の要求した説明変数が、ベースラインと違います: "
            f"{requested['stratify']} / {baseline_requested}"
        )
    return results


def _validated_requested_features(result: dict[str, Any], role: str) -> list[str]:
    """ランが要求した説明変数を返し、使った説明変数がそれと合うことを確かめる。

    使った説明変数（`features`）は、要求した説明変数（`requested_features`）から
    分散0で除いた列（`dropped_constant_features`）を、順序を保って除いたものになる。

    Args:
        result: results.json の辞書。
        role: 役割（エラーの文面に使う）。

    Returns:
        list[str]: 要求した説明変数。

    Raises:
        ValueError: 要求した説明変数が記録されていない、または使った説明変数と合わない場合。
    """
    requested = list(_lookup_required(result, ("requested_features",), role))
    dropped = set(result.get("dropped_constant_features") or [])
    expected = [name for name in requested if name not in dropped]
    if list(result["features"]) != expected:
        raise ValueError(
            f"{role} の説明変数が、要求した列から分散0で除いた列を除いたものと合いません: "
            f"{list(result['features'])} / {expected}"
        )
    return requested


def collect_metrics(results: dict[str, dict[str, Any]]) -> pd.DataFrame:
    """3 構成の評価指標（ランダム分割・Spatial CV）を縦長の表に並べる。

    Args:
        results: 役割 -> results.json。

    Returns:
        pd.DataFrame: `configuration`・`evaluation`・`model`・`metric`・`value`。
    """
    rows: list[dict[str, Any]] = []
    for role, result in results.items():
        for model in RANDOM_SPLIT_MODELS:
            for metric in RANDOM_SPLIT_METRICS:
                rows.append(
                    {
                        "configuration": role,
                        "evaluation": "random_split",
                        "model": model,
                        "metric": metric,
                        "value": float(
                            get_nested(result, ("random_split", model, "metrics", metric))
                        ),
                    }
                )
            for metric in SPATIAL_CV_METRICS:
                rows.append(
                    {
                        "configuration": role,
                        "evaluation": "spatial_cv",
                        "model": model,
                        "metric": metric,
                        "value": float(get_nested(result, ("spatial_cv", model, metric))),
                    }
                )
    return pd.DataFrame(rows)


def compare_baseline_and_flag(
    baseline: dict[str, Any], flag: dict[str, Any]
) -> tuple[dict[str, Any], pd.DataFrame, list[Path]]:
    """ベースラインとフラグ投入の Spatial CV を、fold ごとの対応のある差で比べる。

    Args:
        baseline: ベースラインの results.json。
        flag: フラグ投入の results.json。

    Returns:
        tuple[dict[str, Any], pd.DataFrame, list[Path]]: 差の要約（評価セルのダイジェスト・
            補正 t 区間）、fold ごとの差の表、読んだ fold 別指標 CSV のパス。

    Raises:
        ValueError: 評価セルを使っていない場合、または評価セル・乱数シード・決定木本数・
            fold の行数が一致しない場合。
    """
    for role, result in (("baseline", baseline), ("flag", flag)):
        if result.get("evaluation_cells") is None:
            raise ValueError(f"{role} の結果は共通の評価セルを使っていません。")
    validate_same_evaluation(baseline, flag)
    fold_paths = [
        resolve_recorded_path(get_nested(result, ("spatial_cv", "outputs", "fold_metrics_csv")))
        for result in (baseline, flag)
    ]
    folds = compute_fold_differences(
        pd.read_csv(fold_paths[0], encoding="utf-8"),
        pd.read_csv(fold_paths[1], encoding="utf-8"),
    )
    summary = {
        "difference_direction": DIFFERENCE_DIRECTION,
        "evaluation_cells_digest": baseline["evaluation_cells"]["digest"],
        "spatial_cv_paired": summarize_metric_differences(folds),
    }
    return summary, folds, fold_paths


def build_importance_table(results: dict[str, dict[str, Any]]) -> pd.DataFrame:
    """3 構成の変数の寄与と順位を縦長の表に並べる。

    フラグ投入は変数が 1 つ多いため、構成ごとに順位を付ける（変数の集合が同じことを
    前提にする `compare_importance` は使わない）。

    Args:
        results: 役割 -> results.json。

    Returns:
        pd.DataFrame: `family`・`configuration`・`feature`・`value`・`rank`。
    """
    rows: list[dict[str, Any]] = []
    for family, (keys, by_abs) in IMPORTANCE_FAMILIES.items():
        for role, result in results.items():
            values = get_nested(result, keys)
            ranks = rank_features(values, by_abs)
            for feature, value in values.items():
                rows.append(
                    {
                        "family": family,
                        "configuration": role,
                        "feature": feature,
                        "value": float(value),
                        "rank": ranks[feature],
                    }
                )
    return pd.DataFrame(rows)


def summarize_vif(results: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], pd.DataFrame]:
    """3 構成の VIF を並べ、危険水準を超える変数を挙げる。

    Args:
        results: 役割 -> results.json。

    Returns:
        tuple[dict[str, Any], pd.DataFrame]: 構成ごとの最大値・危険水準を超える変数・
            非有限の変数の要約と、`configuration`・`feature`・`vif` の表。
    """
    rows = []
    summary: dict[str, Any] = {"threshold": VIF_DANGER_THRESHOLD}
    for role, result in results.items():
        vif = result.get("vif", {})
        finite = {name: value for name, value in vif.items() if value is not None}
        summary[role] = {
            "max": max(finite.values()) if finite else None,
            "max_feature": max(finite, key=finite.get) if finite else None,
            "above_threshold": sorted(
                name for name, value in finite.items() if value > VIF_DANGER_THRESHOLD
            ),
            "non_finite": list(result.get("vif_non_finite_features", [])),
            "building": {
                name: value
                for name, value in vif.items()
                if name.startswith(BUILDING_FEATURE_PREFIX)
            },
        }
        rows.extend(
            {"configuration": role, "feature": name, "vif": value} for name, value in vif.items()
        )
    return summary, pd.DataFrame(rows)


def summarize_building_coefficients(results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """建物の変数の標準化係数（線形回帰・ランダム分割）の符号と大きさを構成ごとに並べる。

    Args:
        results: 役割 -> results.json。

    Returns:
        dict[str, Any]: 役割 -> 変数 -> 標準化係数（建物の変数だけ）。
    """
    keys = ("random_split", "linear_regression", "standardized_coefficients")
    return {
        role: {
            name: float(value)
            for name, value in get_nested(result, keys).items()
            if name.startswith(BUILDING_FEATURE_PREFIX)
        }
        for role, result in results.items()
    }


def run_compare_runs(paths: dict[str, Path], output_dir: Path) -> Path:
    """3 構成の分析ランを比べ、結果を保存する。

    Args:
        paths: 役割（baseline・flag・stratify）-> results.json のパス。
        output_dir: 出力先ディレクトリ。

    Returns:
        Path: 結果 JSON のパス。
    """
    output_root = to_absolute(output_dir)
    output_root.mkdir(parents=True, exist_ok=True)
    resolved = {role: resolve_existing_path(path) for role, path in paths.items()}
    results = load_configuration_results(resolved)
    paired, folds, fold_paths = compare_baseline_and_flag(results["baseline"], results["flag"])
    metrics = collect_metrics(results)
    importance = build_importance_table(results)
    vif_summary, vif_table = summarize_vif(results)

    shap_keys = ("shap", "mean_abs_shap")
    shares = {
        role: summarize_feature_group_share(get_nested(result, shap_keys), BUILDING_FEATURE_PREFIX)
        for role, result in results.items()
    }
    share_rows = [
        {"configuration": role, "feature": name, **item}
        for role, share in shares.items()
        for name, item in share["features"].items()
    ]

    tables = {
        "metrics": metrics,
        "importance": importance,
        "vif": vif_table,
        "folds": folds,
        "building_share": pd.DataFrame(share_rows),
    }
    outputs: dict[str, str] = {}
    for key, table in tables.items():
        table_path = output_root / f"configuration_comparison_{key}.csv"
        table.to_csv(table_path, index=False, encoding="utf-8")
        outputs[f"{key}_csv"] = to_project_relative_string(table_path)

    result = {
        "description": (
            "建物の有無の 3 構成（ベースライン: none・フラグ投入: flag・層別: stratify）の"
            "分析ランの比較。ベースラインとフラグ投入は同じ評価セル・同じ fold で回し、"
            "fold ごとの対応のある差を求める。層別は建物があるセルだけから抽出した別の標本の"
            "ため、差の区間は求めず値を並べる。"
        ),
        "results": {role: to_project_relative_string(path) for role, path in resolved.items()},
        "dataset_path": results["baseline"]["dataset_path"],
        "features": {role: result["features"] for role, result in results.items()},
        "sample": {
            role: {
                "sample_size": result["sample_size"],
                "evaluation_cells_digest": (result.get("evaluation_cells") or {}).get("digest"),
                "building_existence": result.get("building_existence"),
            }
            for role, result in results.items()
        },
        "metrics": metrics.to_dict(orient="records"),
        "baseline_vs_flag": paired,
        "vif": vif_summary,
        "building_coefficients": summarize_building_coefficients(results),
        "building_shap_share": {
            "prefix": BUILDING_FEATURE_PREFIX,
            "importance": ".".join(shap_keys),
            **shares,
        },
        "note": (
            "層別の評価指標・寄与は、ベースライン・フラグ投入と標本（建物があるセルだけ）が"
            "違うため、差を標本変動と切り分けられない。"
        ),
        "outputs": outputs,
        "provenance": build_provenance(
            SCRIPT_NAME, [*resolved.values(), *fold_paths], extra_watch_paths=EXTRA_WATCH_PATHS
        ),
    }
    result_path = output_root / "configuration_comparison_results.json"
    save_summary(result, result_path)
    return result_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解釈する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。

    Returns:
        argparse.Namespace: 解釈した引数。`diagnose-misses` の `dataset` はラベル -> パスの
            辞書に変換する。
    """
    parser = argparse.ArgumentParser(
        description="建物の有無の判定の見逃しの診断と、建物の有無の 3 構成の比較。"
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--output-dir", type=Path, required=True, help="出力先ディレクトリ。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    misses_parser = subparsers.add_parser(
        "diagnose-misses", parents=[common], help="判定の見逃しを建物フットプリントと突き合わせる。"
    )
    misses_parser.add_argument(
        "--dataset",
        nargs=2,
        action="append",
        required=True,
        metavar=("LABEL", "PATH"),
        help="ラベルと分析用データセット（データセットごとに繰り返す）。",
    )
    misses_parser.add_argument(
        "--scale", type=int, default=DEFAULT_SCALE_M, help="セルの一辺（m）。"
    )
    misses_parser.add_argument(
        "--min-overlap-area",
        type=float,
        default=DEFAULT_MIN_OVERLAP_AREA_M2,
        help="見逃しとみなす交差面積の下限（m²）。",
    )
    misses_parser.add_argument(
        "--chunk-size",
        type=int,
        default=DEFAULT_CHUNK_SIZE,
        help="交差面積を 1 回に求める建物の件数。",
    )

    runs_parser = subparsers.add_parser(
        "compare-runs", parents=[common], help="建物の有無の 3 構成の分析ランを比べる。"
    )
    runs_parser.add_argument(
        "--baseline", type=Path, required=True, help="none（ベースライン）の results.json。"
    )
    runs_parser.add_argument(
        "--flag", type=Path, required=True, help="flag（フラグ投入）の results.json。"
    )
    runs_parser.add_argument(
        "--stratify", type=Path, required=True, help="stratify（層別）の results.json。"
    )

    args = parser.parse_args(argv)
    if args.command == "diagnose-misses":
        datasets: dict[str, Path] = {}
        for label, path in args.dataset:
            if label in datasets:
                parser.error(f"--dataset のラベルが重複しています: {label}")
            datasets[label] = Path(path)
        args.dataset = datasets
        if args.min_overlap_area < 0:
            parser.error(f"--min-overlap-area は 0 以上にしてください: {args.min_overlap_area}")
        if args.chunk_size <= 0:
            parser.error(f"--chunk-size は正の整数にしてください: {args.chunk_size}")
    return args


def main(argv: list[str] | None = None) -> None:
    """エントリーポイント。

    Args:
        argv: コマンドライン引数（None の場合は `sys.argv` を使う）。
    """
    configure_logging()
    args = parse_arguments(argv)
    if args.command == "diagnose-misses":
        result_path = run_diagnose_misses(
            args.dataset, args.output_dir, args.scale, args.min_overlap_area, args.chunk_size
        )
    else:
        result_path = run_compare_runs(
            {"baseline": args.baseline, "flag": args.flag, "stratify": args.stratify},
            args.output_dir,
        )
    result = json.loads(result_path.read_text(encoding="utf-8"))
    printable = {key: value for key, value in result.items() if key != "provenance"}
    print(json.dumps(printable, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
