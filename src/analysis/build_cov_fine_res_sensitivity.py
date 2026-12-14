"""建物被覆率（BUILD_COV）の補助解像度（fine）を変えたときの感度分析（比較と集計）。

本番の建物テーブル（`build_gba`）は、30 m セルを補助解像度 10 m の格子（fine セル 9 個）に
ラスタ化して被覆率を求めるため、30 m では 10 段階の値しか取らない。補助解像度を 5 m
（fine セル 36 個・37 段階）にした建物テーブルを別の出力先に作り、次の 3 つを比べる。
建物テーブル・データセットの作成と分析ランの実行は既存の CLI（`src.analysis.urban_params`・
`src.analysis.build_dataset`・`src.analysis.analysis_rq3_limited`）に引数を渡して行い、
本スクリプトはその出力だけを読む。

1. `compare-tables`:
   2 つの建物テーブル（基準・比較）を `cell_id` で突き合わせ、列ごとの差の要約統計と、
   `BUILD_DEN > 0` かつ `BUILD_COV = 0` のセル数（小さい建物の取りこぼし）を、
   ROI の全セルと有効域（`IN_ANALYSIS_AREA = 1`）のセルで集計する。差の向きは
   **比較 − 基準**。補助解像度 10 m で作り直したテーブルが本番テーブルと一致するかの
   確認（対照）にも使う。
2. `test-area`:
   ハノイ中心部のテスト領域（2.1 km 四方・EPSG:5897）で、建物の和集合とセルの交差から
   求めた厳密な被覆率と、`buildings.compute()` の値（補助解像度ごと）を比べ、相関・
   平均バイアス・誤差 SD と希釈係数 λ を求める。λ は ROI 全セルの `BUILD_COV` の分散を
   使う式（λ = 1 − 誤差分散 / 観測分散）と、テスト領域で直接求める式
   （λ̂ = Cov(厳密値, 実装値) / Var(実装値)）の両方を記録する。
3. `compare-runs`:
   同じ評価セルで、基準（補助解像度 10 m）と比較（5 m）の建物テーブルから作った
   データセットの分析ランの結果（results.json）を比べる。評価指標・fold ごとの差・
   変数の寄与と順位（`src.common.run_comparison`）に加え、建物の変数の平均絶対 SHAP が
   全変数の合計に占める割合を両方のランで並べる。差の向きは **比較 − 基準**。

使い方（プロジェクトルートで実行）:

    python -m src.analysis.build_cov_fine_res_sensitivity compare-tables \
        --baseline {基準の build_gba.gpkg} --variant {比較の build_gba.gpkg} \
        --mask {mask_roi.gpkg} --label fine10_vs_fine5 --output-dir {出力先}
    python -m src.analysis.build_cov_fine_res_sensitivity test-area \
        --fine-res 10 5 --roi-table 10 {10 m 版の build_gba.gpkg} \
        --roi-table 5 {5 m 版の build_gba.gpkg} --output-dir {出力先}
    python -m src.analysis.build_cov_fine_res_sensitivity compare-runs \
        --baseline {基準の results.json} --variant {比較の results.json} --output-dir {出力先}
"""

from __future__ import annotations

import argparse
import json
import logging
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely
from pyproj import CRS, Transformer
from rasterio.transform import Affine

from src.analysis.urban_params.config import CITY_CONFIG
from src.analysis.urban_params.grid import GridSpec, build_grid
from src.analysis.urban_params.io import LayerResource, get_layer_resource
from src.analysis.urban_params.params import buildings
from src.common.config import PROJECT_ROOT
from src.common.geo_metadata import BBox
from src.common.log_setup import configure_logging
from src.common.paths import resolve_existing_path, to_project_relative_string
from src.common.run_comparison import compare_run_pair, get_nested, rank_features
from src.common.summary import build_provenance, save_summary

logger = logging.getLogger(__name__)

SCRIPT_NAME = "src.analysis.build_cov_fine_res_sensitivity"
CITY = "hanoi"
BUILDING_LAYER_KEY = "open_buildings"

CELL_ID_COLUMN = "cell_id"
MASK_COLUMN = "IN_ANALYSIS_AREA"
COVERAGE_COLUMN = "BUILD_COV"
DENSITY_COLUMN = "BUILD_DEN"
BUILDING_COLUMNS: tuple[str, ...] = ("BUILD_COV", "BUILD_DEN", "BUILD_H_MEAN", "BUILD_H_MAX")
# 建物の変数とみなす説明変数名の接頭辞（BUILD_COV・BUILD_DEN・BUILD_H_MEAN など）
BUILDING_FEATURE_PREFIX = "BUILD_"

# 集計範囲の名前。ROI の全セルと、有効域（IN_ANALYSIS_AREA = 1）のセル
SCOPE_ALL = "roi_all"
SCOPE_ANALYSIS_AREA = "in_analysis_area"

# テスト領域（gis_data_buildings.md 3.5 節の突合と同じ範囲。EPSG:5897、2.1 km 四方）
TEST_AREA_BBOX = BBox(587313.553, 2325238.732, 589413.553, 2327338.732)
DEFAULT_COARSE_RES_M = 30.0
DEFAULT_FINE_RES_M: tuple[float, ...] = (10.0, 5.0)
# 建物を緯度経度の BBox で読むときの余白（度）。投影の歪みで端の建物を落とさないため
WGS84_BBOX_MARGIN_DEG = 0.001
POLYGON_TYPES: tuple[str, ...] = ("Polygon", "MultiPolygon")

DIFFERENCE_DIRECTION = "比較 − 基準"

# 来歴の監視対象に加えるコード。建物テーブルの算出（buildings.py）とグリッドの構築は
# `src/analysis/urban_params/` にあり、test-area はそれを直接呼ぶ。compare-tables の
# 入力もそのコードで作るため、変更されたら比較を計算し直す側で監視する
EXTRA_WATCH_PATHS: tuple[str, ...] = ("src/analysis/urban_params",)


# ---------------------------------------------------------------------------
# 共通
# ---------------------------------------------------------------------------


def to_absolute(path: Path) -> Path:
    """相対パスをプロジェクトルート基準の絶対パスにする（シンボリックリンクはたどらない）。

    Args:
        path: 変換するパス。

    Returns:
        Path: 絶対パス。
    """
    return path if path.is_absolute() else PROJECT_ROOT / path


def finite_or_none(value: float) -> float | None:
    """有限の値はそのまま、NaN・無限大は None にする（JSON に保存できるようにする）。

    Args:
        value: 変換する値。

    Returns:
        float | None: 有限なら float、そうでなければ None。
    """
    value = float(value)
    return value if np.isfinite(value) else None


def pearson_or_none(x: np.ndarray, y: np.ndarray) -> float | None:
    """2 つの配列の Pearson 相関を求める（求められない場合は None）。

    Args:
        x: 1 つ目の値（欠測を含まないこと）。
        y: 2 つ目の値（欠測を含まないこと）。

    Returns:
        float | None: 相関係数。要素が 2 個未満か、どちらかが定数なら None。
    """
    if x.size < 2 or np.ptp(x) == 0 or np.ptp(y) == 0:
        return None
    return float(np.corrcoef(x, y)[0, 1])


# ---------------------------------------------------------------------------
# compare-tables: 建物テーブルの比較
# ---------------------------------------------------------------------------


def read_attribute_table(path: Path, columns: Sequence[str]) -> pd.DataFrame:
    """属性テーブル（GeoPackage）から `cell_id` と指定の列を読む。

    Args:
        path: GeoPackage のパス。
        columns: `cell_id` 以外に読む列。

    Returns:
        pd.DataFrame: `cell_id` と指定の列。

    Raises:
        ValueError: 列が足りない場合、または `cell_id` が重複している場合。
    """
    table = pyogrio.read_dataframe(path, read_geometry=False)
    missing = [name for name in (CELL_ID_COLUMN, *columns) if name not in table.columns]
    if missing:
        raise ValueError(f"列がありません: {missing}（{path}）")
    if table[CELL_ID_COLUMN].duplicated().any():
        raise ValueError(f"cell_id が重複しています: {path}")
    return table[[CELL_ID_COLUMN, *columns]]


def align_tables(
    baseline: pd.DataFrame, variant: pd.DataFrame, columns: Sequence[str]
) -> pd.DataFrame:
    """2 つのテーブルを `cell_id` で突き合わせる。

    Args:
        baseline: 基準のテーブル。
        variant: 比較のテーブル。
        columns: 比べる列。

    Returns:
        pd.DataFrame: `cell_id` と、列ごとの `{列}_baseline`・`{列}_variant`（`cell_id` 順）。

    Raises:
        ValueError: 2 つのテーブルのセルの集合が一致しない場合（セルの違いが差に混ざるのを
            防ぐため）。
    """
    baseline_ids = set(baseline[CELL_ID_COLUMN])
    variant_ids = set(variant[CELL_ID_COLUMN])
    if baseline_ids != variant_ids:
        raise ValueError(
            "2 つのテーブルのセルが一致しません: "
            f"基準のみ {len(baseline_ids - variant_ids)} 件・"
            f"比較のみ {len(variant_ids - baseline_ids)} 件"
        )
    merged = baseline[[CELL_ID_COLUMN, *columns]].merge(
        variant[[CELL_ID_COLUMN, *columns]],
        on=CELL_ID_COLUMN,
        suffixes=("_baseline", "_variant"),
        validate="one_to_one",
    )
    return merged.sort_values(CELL_ID_COLUMN, ignore_index=True)


def summarize_column_difference(baseline: np.ndarray, variant: np.ndarray) -> dict[str, Any]:
    """1 列の 2 版の値の差を要約する。

    欠測（NaN）は高さの列にだけ現れる（有効な高さの建物が無いセル）。差の統計は両方が
    有限のセルで求め、欠測の位置が食い違うセルの数は別に数える。分散・SD は不偏分散
    （ddof=1）とする。

    Args:
        baseline: 基準の値。
        variant: 比較の値（`baseline` と同じセル順）。

    Returns:
        dict[str, Any]: セル数・欠測の数・一致するセルの数・各版の平均と SD と分散・
            差（比較 − 基準）の平均・SD・平均絶対差・最大絶対差・相関・取りうる値の数。
    """
    baseline = np.asarray(baseline, dtype=np.float64)
    variant = np.asarray(variant, dtype=np.float64)
    baseline_nan = np.isnan(baseline)
    variant_nan = np.isnan(variant)
    both = ~baseline_nan & ~variant_nan
    b = baseline[both]
    v = variant[both]
    difference = v - b
    identical = int((b == v).sum()) + int((baseline_nan & variant_nan).sum())
    return {
        "n_cells": int(baseline.size),
        "n_both_finite": int(both.sum()),
        "n_nan_baseline": int(baseline_nan.sum()),
        "n_nan_variant": int(variant_nan.sum()),
        "n_nan_mismatch": int((baseline_nan != variant_nan).sum()),
        "n_identical": identical,
        "all_identical": identical == baseline.size,
        "mean_baseline": finite_or_none(b.mean()) if b.size else None,
        "mean_variant": finite_or_none(v.mean()) if v.size else None,
        "sd_baseline": finite_or_none(b.std(ddof=1)) if b.size > 1 else None,
        "sd_variant": finite_or_none(v.std(ddof=1)) if v.size > 1 else None,
        "var_baseline": finite_or_none(b.var(ddof=1)) if b.size > 1 else None,
        "var_variant": finite_or_none(v.var(ddof=1)) if v.size > 1 else None,
        "mean_difference": finite_or_none(difference.mean()) if b.size else None,
        "sd_difference": finite_or_none(difference.std(ddof=1)) if b.size > 1 else None,
        "mean_abs_difference": finite_or_none(np.abs(difference).mean()) if b.size else None,
        "max_abs_difference": finite_or_none(np.abs(difference).max()) if b.size else None,
        "pearson": pearson_or_none(b, v),
        "n_unique_baseline": int(np.unique(b).size),
        "n_unique_variant": int(np.unique(v).size),
    }


def count_coverage_dropouts(density: np.ndarray, coverage: np.ndarray) -> dict[str, Any]:
    """`BUILD_DEN > 0` かつ `BUILD_COV = 0` のセル（小さい建物の取りこぼし）を数える。

    Args:
        density: `BUILD_DEN`（棟/ha）。
        coverage: `BUILD_COV`（0〜1）。

    Returns:
        dict[str, Any]: `BUILD_DEN > 0` のセル数・うち `BUILD_COV = 0` のセル数・その割合。
    """
    density = np.asarray(density, dtype=np.float64)
    coverage = np.asarray(coverage, dtype=np.float64)
    occupied = density > 0
    dropped = occupied & (coverage == 0)
    n_occupied = int(occupied.sum())
    return {
        "n_density_positive": n_occupied,
        "n_density_positive_coverage_zero": int(dropped.sum()),
        "share": float(dropped.sum() / n_occupied) if n_occupied else None,
    }


def summarize_table_pair(aligned: pd.DataFrame, columns: Sequence[str]) -> dict[str, Any]:
    """突き合わせたテーブルの 1 つの集計範囲について、列ごとの差と取りこぼしを要約する。

    Args:
        aligned: `align_tables` の戻り値（集計範囲で絞り込み済み）。
        columns: 比べる列（`BUILD_COV`・`BUILD_DEN` を含むこと）。

    Returns:
        dict[str, Any]: `columns`（列 -> 差の要約）と `coverage_dropouts`（版 -> 取りこぼし）。
    """
    column_summaries = {
        name: summarize_column_difference(
            aligned[f"{name}_baseline"].to_numpy(), aligned[f"{name}_variant"].to_numpy()
        )
        for name in columns
    }
    dropouts = {
        version: count_coverage_dropouts(
            aligned[f"{DENSITY_COLUMN}_{version}"].to_numpy(),
            aligned[f"{COVERAGE_COLUMN}_{version}"].to_numpy(),
        )
        for version in ("baseline", "variant")
    }
    return {"columns": column_summaries, "coverage_dropouts": dropouts}


def build_scope_masks(aligned: pd.DataFrame, mask: pd.DataFrame) -> dict[str, np.ndarray]:
    """集計範囲（ROI の全セル・有効域のセル）ごとの行の選択を作る。

    Args:
        aligned: `align_tables` の戻り値。
        mask: `cell_id` と `IN_ANALYSIS_AREA` を持つ表。

    Returns:
        dict[str, np.ndarray]: 集計範囲の名前 -> 真偽値の配列（`aligned` の行順）。

    Raises:
        ValueError: 有効域の表に無いセルがある場合。
    """
    in_area = aligned[[CELL_ID_COLUMN]].merge(
        mask[[CELL_ID_COLUMN, MASK_COLUMN]], on=CELL_ID_COLUMN, how="left", validate="one_to_one"
    )[MASK_COLUMN]
    if in_area.isna().any():
        raise ValueError(f"有効域の表に無いセルがあります: {int(in_area.isna().sum())} 件")
    return {
        SCOPE_ALL: np.ones(len(aligned), dtype=bool),
        SCOPE_ANALYSIS_AREA: (in_area.to_numpy() == 1),
    }


def flatten_table_summary(scopes: dict[str, dict[str, Any]]) -> pd.DataFrame:
    """集計範囲ごとの要約を CSV 用の縦長の表にする。

    Args:
        scopes: 集計範囲 -> `summarize_table_pair` の戻り値。

    Returns:
        pd.DataFrame: 1 行が「集計範囲 × 列」の表。
    """
    rows = [
        {"scope": scope, "column": name, **summary}
        for scope, content in scopes.items()
        for name, summary in content["columns"].items()
    ]
    return pd.DataFrame(rows)


def run_compare_tables(
    baseline_path: Path, variant_path: Path, mask_path: Path, label: str, output_dir: Path
) -> Path:
    """2 つの建物テーブルを比べ、結果を保存する。

    Args:
        baseline_path: 基準の建物テーブル。
        variant_path: 比較の建物テーブル。
        mask_path: 有効域のテーブル（`mask_roi`）。
        label: 出力ファイル名の接頭辞（例: `fine10_vs_fine5`）。
        output_dir: 出力先ディレクトリ。

    Returns:
        Path: 結果 JSON のパス。
    """
    baseline_path, variant_path, mask_path = (
        to_absolute(path) for path in (baseline_path, variant_path, mask_path)
    )
    output_root = to_absolute(output_dir)
    output_root.mkdir(parents=True, exist_ok=True)

    logger.info("基準のテーブルを読み込みます: %s", baseline_path)
    baseline = read_attribute_table(baseline_path, BUILDING_COLUMNS)
    logger.info("比較のテーブルを読み込みます: %s", variant_path)
    variant = read_attribute_table(variant_path, BUILDING_COLUMNS)
    mask = read_attribute_table(mask_path, (MASK_COLUMN,))
    aligned = align_tables(baseline, variant, BUILDING_COLUMNS)
    logger.info("突き合わせたセル: %d 件", len(aligned))

    scopes = {
        scope: summarize_table_pair(aligned.loc[selected], BUILDING_COLUMNS)
        for scope, selected in build_scope_masks(aligned, mask).items()
    }
    table_path = output_root / f"{label}_table_comparison.csv"
    flatten_table_summary(scopes).to_csv(table_path, index=False, encoding="utf-8")

    result = {
        "description": "補助解像度を変えた建物テーブルの比較（cell_id で突き合わせ）。",
        "label": label,
        "difference_direction": DIFFERENCE_DIRECTION,
        "baseline_table": to_project_relative_string(baseline_path),
        "variant_table": to_project_relative_string(variant_path),
        "mask_table": to_project_relative_string(mask_path),
        "tables_identical": all(
            summary["all_identical"] for summary in scopes[SCOPE_ALL]["columns"].values()
        ),
        "scopes": scopes,
        "outputs": {"table_comparison_csv": to_project_relative_string(table_path)},
        "provenance": build_provenance(
            SCRIPT_NAME,
            [baseline_path, variant_path, mask_path],
            extra_watch_paths=EXTRA_WATCH_PATHS,
        ),
    }
    result_path = output_root / f"{label}_table_comparison_results.json"
    save_summary(result, result_path)
    return result_path


# ---------------------------------------------------------------------------
# test-area: テスト領域での厳密値との突合
# ---------------------------------------------------------------------------


def build_cell_polygons(grid_spec: GridSpec) -> np.ndarray:
    """coarse セルのポリゴンを行優先（`compute()` の配列を平らにした順）で作る。

    Args:
        grid_spec: グリッドの仕様。

    Returns:
        np.ndarray: shapely のポリゴンの 1 次元配列（長さは coarse セルの数）。
    """
    transform: Affine = grid_spec.coarse_transform
    n_rows, n_cols = grid_spec.coarse_shape
    cols, rows = np.meshgrid(np.arange(n_cols), np.arange(n_rows))
    left = transform.c + cols.ravel() * transform.a
    top = transform.f + rows.ravel() * transform.e
    return shapely.box(left, top + transform.e, left + transform.a, top)


def grid_extent_polygon(grid_spec: GridSpec) -> shapely.Polygon:
    """coarse グリッド全体の範囲のポリゴンを返す（外周の余白を含む）。

    Args:
        grid_spec: グリッドの仕様。

    Returns:
        shapely.Polygon: グリッドの外枠。
    """
    transform: Affine = grid_spec.coarse_transform
    n_rows, n_cols = grid_spec.coarse_shape
    return shapely.box(
        transform.c,
        transform.f + n_rows * transform.e,
        transform.c + n_cols * transform.a,
        transform.f,
    )


def extract_polygons(geometries: np.ndarray) -> np.ndarray:
    """ジオメトリから面（ポリゴン）だけを取り出す。不正なジオメトリは修復してから使う。

    Args:
        geometries: shapely のジオメトリの配列。

    Returns:
        np.ndarray: 空でないポリゴンの配列（マルチポリゴン・ジオメトリコレクションは、
        入れ子になったものも含めて構成ポリゴンまで分ける）。
    """
    geometries = np.asarray(geometries, dtype=object)
    present = ~shapely.is_missing(geometries)
    geometries = geometries[present]
    invalid = ~shapely.is_valid(geometries)
    if invalid.any():
        geometries = geometries.copy()
        geometries[invalid] = shapely.make_valid(geometries[invalid])
    # 修復の結果は GeometryCollection(MultiPolygon, LineString) のように入れ子になることが
    # あるため、集合型が残らなくなるまで分解する
    collection_types = [shapely.GeometryType.MULTIPOLYGON, shapely.GeometryType.GEOMETRYCOLLECTION]
    parts = shapely.get_parts(geometries)
    nested = np.isin(shapely.get_type_id(parts), collection_types)
    while nested.any():
        parts = np.concatenate([parts[~nested], shapely.get_parts(parts[nested])])
        nested = np.isin(shapely.get_type_id(parts), collection_types)
    is_polygon = shapely.get_type_id(parts) == shapely.GeometryType.POLYGON
    parts = parts[is_polygon]
    return parts[~shapely.is_empty(parts)]


def compute_exact_coverage(
    building_geometries: np.ndarray, cell_polygons: np.ndarray
) -> tuple[np.ndarray, dict[str, Any]]:
    """建物の和集合とセルの交差の面積から、セルごとの厳密な被覆率を求める。

    QGIS の `native:dissolve`（建物同士の重なりを解消）→ `native:intersection`（セルとの
    交差）→ 面積合計 ÷ セル面積、と同じ手順である。重なりを解消しないと、重なった部分を
    二重に数えて被覆率が過大になる。

    Args:
        building_geometries: 建物のジオメトリ（解析用 CRS に投影済み）。
        cell_polygons: セルのポリゴン（`build_cell_polygons` の戻り値）。

    Returns:
        tuple[np.ndarray, dict[str, Any]]: セルごとの被覆率（0〜1）と、建物の面積の要約
            （ポリゴン数・面積の合計・和集合の面積・重なりの割合）。
    """
    polygons = extract_polygons(building_geometries)
    cell_area = shapely.area(cell_polygons)
    if polygons.size == 0:
        return np.zeros(cell_polygons.size), {"n_polygons": 0}
    union = shapely.union_all(polygons)
    union_parts = shapely.get_parts(union)
    tree = shapely.STRtree(union_parts)
    cell_index, part_index = tree.query(cell_polygons, predicate="intersects")
    overlap_area = shapely.area(
        shapely.intersection(cell_polygons[cell_index], union_parts[part_index])
    )
    covered = np.bincount(cell_index, weights=overlap_area, minlength=cell_polygons.size)
    footprint_area = float(shapely.area(polygons).sum())
    union_area = float(shapely.area(union))
    summary = {
        "n_polygons": int(polygons.size),
        "footprint_area_sum_m2": footprint_area,
        "union_area_m2": union_area,
        "overlap_share": 1.0 - union_area / footprint_area,
    }
    return covered / cell_area, summary


def summarize_accuracy(exact: np.ndarray, approx: np.ndarray) -> dict[str, Any]:
    """厳密値に対する実装値（ラスタ化による近似）の精度を要約する。

    Args:
        exact: 厳密な被覆率。
        approx: 実装の被覆率（同じセル順）。

    Returns:
        dict[str, Any]: セル数・相関・平均バイアス（実装 − 厳密）・誤差 SD（ddof=1）・
            平均絶対誤差・最大絶対誤差・テスト領域で直接求めた希釈係数
            λ̂ = Cov(厳密, 実装) / Var(実装)・取りうる値の数・厳密値が正で実装値が 0 の
            セル数・各値の平均。
    """
    exact = np.asarray(exact, dtype=np.float64)
    approx = np.asarray(approx, dtype=np.float64)
    error = approx - exact
    approx_var = approx.var(ddof=1)
    covariance = np.cov(exact, approx, ddof=1)[0, 1]
    return {
        "n_cells": int(exact.size),
        "pearson": pearson_or_none(exact, approx),
        "mean_bias": float(error.mean()),
        "error_sd": float(error.std(ddof=1)),
        "mean_abs_error": float(np.abs(error).mean()),
        "max_abs_error": float(np.abs(error).max()),
        "lambda_direct": float(covariance / approx_var) if approx_var > 0 else None,
        "n_unique_approx": int(np.unique(approx).size),
        "n_exact_positive_approx_zero": int(((exact > 0) & (approx == 0)).sum()),
        "mean_exact": float(exact.mean()),
        "mean_approx": float(approx.mean()),
    }


def dilution_factor(error_sd: float, observed_variance: float) -> float:
    """測定誤差による回帰係数の縮み（希釈係数）λ = 1 − 誤差分散 / 観測分散 を求める。

    観測値 = 真値 + 誤差（誤差は真値と独立）とみなすと、観測分散 = 真値の分散 + 誤差分散
    であり、λ = 真値の分散 / 観測分散 となる。

    Args:
        error_sd: 誤差の標準偏差。
        observed_variance: 観測値（実装の被覆率）の分散。

    Returns:
        float: 希釈係数。

    Raises:
        ValueError: 観測分散が正でない場合。
    """
    if observed_variance <= 0:
        raise ValueError(f"観測分散は正である必要があります: {observed_variance}")
    return 1.0 - error_sd**2 / observed_variance


def read_test_area_buildings(resource: LayerResource, extent: shapely.Polygon) -> gpd.GeoDataFrame:
    """建物レイヤから、範囲（解析用 CRS）に交わる建物を元の CRS のまま読む。

    Args:
        resource: 建物レイヤ。
        extent: 解析用 CRS 上の範囲。

    Returns:
        gpd.GeoDataFrame: 範囲に交わる建物（元の CRS。高さ・分散の列を含む）。
    """
    to_source = Transformer.from_crs(resource.analysis_crs, resource.source_crs, always_xy=True)
    minx, miny, maxx, maxy = shapely.bounds(
        shapely.transform(extent.segmentize(100.0), to_source.transform, interleaved=False)
    )
    margin = WGS84_BBOX_MARGIN_DEG
    columns = [buildings.HEIGHT_FIELD, buildings.HEIGHT_VARIANCE_FIELD]
    frame = gpd.read_file(
        resource.path,
        layer=resource.layer_name,
        bbox=(minx - margin, miny - margin, maxx + margin, maxy + margin),
        columns=columns,
    )
    frame = frame.set_crs(resource.source_crs, allow_override=True)
    projected = frame.geometry.to_crs(resource.analysis_crs)
    return frame.loc[projected.intersects(extent).to_numpy()]


def compute_implemented_coverage(
    subset: gpd.GeoDataFrame, resource: LayerResource, grid_spec: GridSpec, work_dir: Path
) -> np.ndarray:
    """建物の部分集合を一時ファイルに書き、`buildings.compute()` で被覆率を求める。

    `compute()` はレイヤ（ファイル）を受け取るため、テスト領域の建物だけを書いた
    GeoPackage を作って渡す。読み込みから算出までの経路は本番と同じになる。

    Args:
        subset: 建物の部分集合（`resource` の元の CRS）。
        resource: 元の建物レイヤ（CRS とレイヤ名を引き継ぐ）。
        grid_spec: テスト領域のグリッド。
        work_dir: 一時ファイルを書くディレクトリ。

    Returns:
        np.ndarray: セルごとの被覆率（行優先で平らにした 1 次元配列）。
    """
    subset_path = work_dir / f"test_area_buildings_{grid_spec.fine_res_m:g}m.gpkg"
    subset.to_file(subset_path, layer=resource.layer_name, driver="GPKG")
    subset_resource = LayerResource(
        subset_path,
        resource.layer_name,
        resource.source_crs,
        resource.analysis_crs,
        resource.to_analysis,
        resource.from_analysis,
    )
    extent = grid_extent_polygon(grid_spec)
    bbox = BBox(*shapely.bounds(extent))
    columns = buildings.compute(subset_resource, bbox, grid_spec)
    return columns[COVERAGE_COLUMN].astype(np.float64).ravel()


def read_coverage_variance(table_path: Path) -> float:
    """建物テーブルの全セルの `BUILD_COV` の分散（ddof=1）を求める。

    Args:
        table_path: 建物テーブル。

    Returns:
        float: 分散。
    """
    table = read_attribute_table(table_path, (COVERAGE_COLUMN,))
    return float(table[COVERAGE_COLUMN].to_numpy(dtype=np.float64).var(ddof=1))


def run_test_area(
    fine_resolutions: Sequence[float],
    coarse_res_m: float,
    roi_tables: dict[float, Path],
    output_dir: Path,
) -> Path:
    """テスト領域で厳密値と実装値（補助解像度ごと）を比べ、結果を保存する。

    Args:
        fine_resolutions: 比べる補助解像度（m）。
        coarse_res_m: セルの解像度（m）。
        roi_tables: 補助解像度 -> ROI 全域の建物テーブル（λ の観測分散に使う。無い解像度は
            λ を求めない）。
        output_dir: 出力先ディレクトリ。

    Returns:
        Path: 結果 JSON のパス。

    Raises:
        ValueError: 補助解像度ごとにセルの並びが変わった場合（解像度で比べられないため）、
            またはテスト領域のセルが 2 個未満の場合（誤差の標本 SD が求まらないため）。
    """
    output_root = to_absolute(output_dir)
    city_cfg = CITY_CONFIG[CITY]
    analysis_crs = CRS.from_epsg(int(city_cfg["analysis_epsg"]))

    grids = {
        fine: build_grid(TEST_AREA_BBOX, analysis_crs, coarse_res_m, fine)
        for fine in fine_resolutions
    }
    shapes = {grid.coarse_shape for grid in grids.values()}
    transforms = {tuple(grid.coarse_transform) for grid in grids.values()}
    if len(shapes) != 1 or len(transforms) != 1:
        raise ValueError(f"補助解像度によってセルの並びが変わりました: {shapes}")
    reference_grid = next(iter(grids.values()))
    n_rows, n_cols = reference_grid.coarse_shape
    if n_rows * n_cols < 2:
        raise ValueError(
            f"テスト領域のセルが {n_rows * n_cols} 個しかありません。"
            f"誤差の標本 SD を求めるには 2 個以上が必要です（セルの解像度 {coarse_res_m:g} m）。"
        )
    output_root.mkdir(parents=True, exist_ok=True)
    resource = get_layer_resource(city_cfg, BUILDING_LAYER_KEY, analysis_crs)
    logger.info("テスト領域の coarse セル: %s", reference_grid.coarse_shape)

    extent = grid_extent_polygon(reference_grid)
    subset = read_test_area_buildings(resource, extent)
    logger.info("テスト領域に交わる建物: %d 件", len(subset))
    cell_polygons = build_cell_polygons(reference_grid)
    exact, building_summary = compute_exact_coverage(
        subset.geometry.to_crs(analysis_crs).to_numpy(), cell_polygons
    )

    cells = pd.DataFrame(
        {
            "row": np.repeat(
                np.arange(reference_grid.coarse_shape[0]), reference_grid.coarse_shape[1]
            ),
            "col": np.tile(
                np.arange(reference_grid.coarse_shape[1]), reference_grid.coarse_shape[0]
            ),
            "exact": exact,
        }
    )
    accuracy: dict[str, Any] = {}
    inputs = [resource.path]
    with tempfile.TemporaryDirectory() as work:
        for fine, grid in grids.items():
            logger.info("補助解像度 %g m で被覆率を算出します。", fine)
            approx = compute_implemented_coverage(subset, resource, grid, Path(work))
            cells[f"approx_fine{fine:g}"] = approx
            summary = summarize_accuracy(exact, approx)
            table_path = roi_tables.get(fine)
            if table_path is not None:
                table_path = to_absolute(table_path)
                variance = read_coverage_variance(table_path)
                summary["roi_table"] = to_project_relative_string(table_path)
                summary["roi_coverage_variance"] = variance
                summary["lambda_roi_variance"] = dilution_factor(summary["error_sd"], variance)
                inputs.append(table_path)
            accuracy[f"{fine:g}"] = summary

    cells_path = output_root / "test_area_cells.csv"
    cells.to_csv(cells_path, index=False, encoding="utf-8")
    result = {
        "description": (
            "テスト領域での BUILD_COV の精度（厳密値: 建物の和集合とセルの交差の面積 ÷ "
            "セル面積、実装値: buildings.compute() のラスタ化）。"
        ),
        "error_direction": "実装 − 厳密",
        "test_area": {
            "bbox": [
                TEST_AREA_BBOX.minx,
                TEST_AREA_BBOX.miny,
                TEST_AREA_BBOX.maxx,
                TEST_AREA_BBOX.maxy,
            ],
            "crs": analysis_crs.to_string(),
            "coarse_res_m": coarse_res_m,
            "coarse_shape": list(reference_grid.coarse_shape),
            "n_buildings": int(len(subset)),
            **building_summary,
        },
        "lambda_definitions": {
            "lambda_roi_variance": (
                "1 − 誤差 SD² / ROI 全セルの BUILD_COV の分散（ddof=1）。"
                "gis_data_buildings.md 3.5 節の λ と同じ式"
            ),
            "lambda_direct": "Cov(厳密, 実装) / Var(実装)（テスト領域のセルで求める）",
        },
        "accuracy": accuracy,
        "outputs": {"test_area_cells_csv": to_project_relative_string(cells_path)},
        "provenance": build_provenance(SCRIPT_NAME, inputs, extra_watch_paths=EXTRA_WATCH_PATHS),
    }
    result_path = output_root / "test_area_accuracy_results.json"
    save_summary(result, result_path)
    return result_path


# ---------------------------------------------------------------------------
# compare-runs: 分析ランの比較
# ---------------------------------------------------------------------------


def summarize_feature_group_share(
    importance: dict[str, float], prefix: str = BUILDING_FEATURE_PREFIX
) -> dict[str, Any]:
    """接頭辞で選んだ変数群の寄与・順位と、全変数の寄与の合計に占める割合を求める。

    Args:
        importance: 特徴量 -> 寄与（平均絶対 SHAP など、0 以上の値）。
        prefix: 変数群を選ぶ接頭辞。

    Returns:
        dict[str, Any]: `features`（変数 -> 寄与・順位・割合）・`group_share`（群の割合の
            合計）・`total`（全変数の寄与の合計）・`n_features`。

    Raises:
        ValueError: 接頭辞に当たる変数が無い場合、または寄与の合計が正でない場合。
    """
    selected = sorted(name for name in importance if name.startswith(prefix))
    if not selected:
        raise ValueError(f"接頭辞 {prefix} の変数がありません: {sorted(importance)}")
    total = float(sum(importance.values()))
    if total <= 0:
        raise ValueError(f"寄与の合計が正ではありません: {total}")
    ranks = rank_features(importance, by_abs=False)
    features = {
        name: {
            "value": float(importance[name]),
            "rank": ranks[name],
            "share": float(importance[name]) / total,
        }
        for name in selected
    }
    return {
        "features": features,
        "group_share": sum(item["share"] for item in features.values()),
        "total": total,
        "n_features": len(importance),
    }


def run_compare_runs(baseline_path: Path, variant_path: Path, output_dir: Path) -> Path:
    """基準・比較の分析ランを比べ、結果を保存する。

    Args:
        baseline_path: 基準（補助解像度 10 m）の results.json。
        variant_path: 比較（補助解像度 5 m）の results.json。
        output_dir: 出力先ディレクトリ。

    Returns:
        Path: 結果 JSON のパス。
    """
    output_root = to_absolute(output_dir)
    output_root.mkdir(parents=True, exist_ok=True)
    baseline_path = resolve_existing_path(baseline_path)
    variant_path = resolve_existing_path(variant_path)
    summary, tables, inputs = compare_run_pair("limited", baseline_path, variant_path)

    shap_keys = ("shap", "mean_abs_shap")
    shares = {}
    share_rows = []
    for version, path in (("baseline", baseline_path), ("variant", variant_path)):
        result = json.loads(path.read_text(encoding="utf-8"))
        shares[version] = summarize_feature_group_share(get_nested(result, shap_keys))
        for name, item in shares[version]["features"].items():
            share_rows.append({"version": version, "feature": name, **item})

    outputs: dict[str, str] = {}
    for key, table in tables.items():
        table_path = output_root / f"run_comparison_{key}.csv"
        table.to_csv(table_path, index=False, encoding="utf-8")
        outputs[f"{key}_csv"] = to_project_relative_string(table_path)
    share_path = output_root / "run_comparison_building_share.csv"
    pd.DataFrame(share_rows).to_csv(share_path, index=False, encoding="utf-8")
    outputs["building_share_csv"] = to_project_relative_string(share_path)

    result = {
        "description": (
            "補助解像度 10 m（基準）と 5 m（比較）の建物テーブルから作ったデータセットの"
            "分析ランの比較（同じ評価セル）。"
        ),
        "difference_direction": DIFFERENCE_DIRECTION,
        "comparison": summary,
        "building_shap_share": {
            "prefix": BUILDING_FEATURE_PREFIX,
            "importance": ".".join(shap_keys),
            **shares,
            "group_share_difference": shares["variant"]["group_share"]
            - shares["baseline"]["group_share"],
        },
        "outputs": outputs,
        "provenance": build_provenance(SCRIPT_NAME, inputs, extra_watch_paths=EXTRA_WATCH_PATHS),
    }
    result_path = output_root / "run_comparison_results.json"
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
        argparse.Namespace: 解釈した引数。`test-area` の `roi_table` は
            補助解像度 -> パスの辞書に変換する。
    """
    parser = argparse.ArgumentParser(
        description="建物被覆率の補助解像度を変えたときの感度分析（比較と集計）。"
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--output-dir", type=Path, required=True, help="出力先ディレクトリ。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    tables_parser = subparsers.add_parser(
        "compare-tables", parents=[common], help="2 つの建物テーブルを比べる。"
    )
    tables_parser.add_argument("--baseline", type=Path, required=True, help="基準の建物テーブル。")
    tables_parser.add_argument("--variant", type=Path, required=True, help="比較の建物テーブル。")
    tables_parser.add_argument(
        "--mask", type=Path, required=True, help="有効域のテーブル（mask_roi.gpkg）。"
    )
    tables_parser.add_argument(
        "--label", required=True, help="出力ファイル名の接頭辞（例: fine10_vs_fine5）。"
    )

    area_parser = subparsers.add_parser(
        "test-area", parents=[common], help="テスト領域で厳密値と実装値を比べる。"
    )
    area_parser.add_argument(
        "--fine-res",
        type=float,
        nargs="+",
        default=list(DEFAULT_FINE_RES_M),
        help="比べる補助解像度（m）。",
    )
    area_parser.add_argument(
        "--coarse-res", type=float, default=DEFAULT_COARSE_RES_M, help="セルの解像度（m）。"
    )
    area_parser.add_argument(
        "--roi-table",
        nargs=2,
        action="append",
        default=[],
        metavar=("FINE_RES", "TABLE"),
        help="λ の観測分散に使う ROI 全域の建物テーブル（補助解像度ごとに繰り返す）。",
    )

    runs_parser = subparsers.add_parser(
        "compare-runs", parents=[common], help="基準・比較の分析ランを比べる。"
    )
    runs_parser.add_argument(
        "--baseline", type=Path, required=True, help="基準（10 m）の results.json。"
    )
    runs_parser.add_argument(
        "--variant", type=Path, required=True, help="比較（5 m）の results.json。"
    )

    args = parser.parse_args(argv)
    if args.command == "test-area":
        roi_tables: dict[float, Path] = {}
        for fine_text, table in args.roi_table:
            try:
                fine = float(fine_text)
            except ValueError:
                parser.error(f"--roi-table の補助解像度が数値ではありません: {fine_text}")
            if fine not in args.fine_res:
                parser.error(f"--roi-table の補助解像度が --fine-res にありません: {fine_text}")
            if fine in roi_tables:
                parser.error(f"--roi-table の補助解像度が重複しています: {fine_text}")
            roi_tables[fine] = Path(table)
        args.roi_table = roi_tables
        if len(set(args.fine_res)) != len(args.fine_res):
            parser.error("--fine-res に重複があります。")
    return args


def main(argv: list[str] | None = None) -> None:
    """エントリーポイント。

    Args:
        argv: コマンドライン引数（None の場合は `sys.argv` を使う）。
    """
    configure_logging()
    args = parse_arguments(argv)
    if args.command == "compare-tables":
        result_path = run_compare_tables(
            args.baseline, args.variant, args.mask, args.label, args.output_dir
        )
    elif args.command == "test-area":
        result_path = run_test_area(args.fine_res, args.coarse_res, args.roi_table, args.output_dir)
    else:
        result_path = run_compare_runs(args.baseline, args.variant, args.output_dir)
    result = json.loads(result_path.read_text(encoding="utf-8"))
    printable = {key: value for key, value in result.items() if key != "provenance"}
    print(json.dumps(printable, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
