"""保存済みのデータセットから、修士論文の説明変数の分布図（300 m のセル）を描く。

モデルに実際に入れた説明変数（分析グリッドのセルに集計した後の値）が ROI 内でどう
分布するかを、変数ごとの小さな地図を並べた図（スモールマルチプル）で示す。

- 値は再計算しない。保存済みのデータセット（``data/output/datasets/``）の値をそのまま描く
- 描くセルは、保存済みの分析結果 JSON に記録された条件（分析対象範囲・LST の有効画素率の
  下限・品質列・人口のソース）で、分析モジュールの関数を呼んで選ぶ。有効セルの定義
  （建物高さの補完を含む）を本モジュールで書き直さないためである。選んだセルの数が結果
  JSON の母数と一致しなければ止める
- データセットは、結果 JSON の来歴に記録された SHA-256 と一致しなければ止める
  （結果を出した後に作り直されたデータセットを描かないため）
- 描く変数は結果 JSON の ``features``（モデルに実際に入れた列）から取る。本文の図の
  6 変数は固定の一覧とし、RQ1 の結果の上位 6 変数と顔ぶれが一致しなければ止める

描く図（既定の出力先は ``images/results/``）:

- 本文: RQ1 の平均絶対 SHAP の上位 6 変数（衛星＋公開GISデータ）
- 付録: 衛星＋公開GISデータの 14 変数と、衛星データのみの NDWI

データセットはジオメトリを持たず、セル中心の経緯度（``lon``・``lat``）だけを持つ。
経緯度をグリッドの座標系（EPSG:5897）に戻してセルの行・列の番号に丸め、2 次元の配列に
並べて描く。

入力（データセット・結果 JSON・ROI・都心部の範囲）は ``--data-root`` のチェックアウトの
``data/`` から読む。worktree には ``data/`` が無いため、worktree で作業するときは
``data/`` のあるチェックアウトのルートを渡す。

実行例::

    python -m src.visualization.thesis_parameter_maps --data-root <data_root>

``<data_root>`` は ``data/`` のあるチェックアウトのルート。
"""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import matplotlib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from pyproj import Transformer

from src.analysis import analysis_rq3_limited, analysis_rq3_satellite_only
from src.common.config import (
    HANOI_VN2000_CRS,
    PRIMARY_OBSERVATION_ID,
    PROJECT_ROOT,
    WGS84_CRS,
)
from src.common.summary import compute_file_sha256
from src.visualization.thesis_results_figures import (
    LIMITED,
    SATELLITE_ONLY,
    configure_fonts,
    feature_label,
    save_figure,
)

logger = logging.getLogger(__name__)

# 分析グリッドの座標系（VN-2000 TM-3 zone 482）とセルの一辺（m）
GRID_CRS = HANOI_VN2000_CRS
CELL_SIZE_M = 300
# セル中心の座標が格子の中心から離れてよい量（m）。経緯度との往復の丸め誤差だけを許す
GRID_SNAP_TOLERANCE_M = 1.0

# 採用構成の RQ2（300 m・全域）の保存済み結果（scripts/reproducibility_targets.json の
# rq2_satellite_only_roi_300m・rq2_limited_roi_300m の reference_results と同じ）
OUTPUT_ROOT = Path("data") / "output"
DEFAULT_RESULTS_JSONS: dict[str, Path] = {
    SATELLITE_ONLY: OUTPUT_ROOT
    / "satellite_only_cellbased"
    / f"{PRIMARY_OBSERVATION_ID}_rq2_scale"
    / f"dataset_satellite_only_masksurvey_{PRIMARY_OBSERVATION_ID}_hanoi_300m_results.json",
    LIMITED: OUTPUT_ROOT
    / "limited"
    / f"{PRIMARY_OBSERVATION_ID}_rq2_scale"
    / (
        f"dataset_limited_masksurvey_{PRIMARY_OBSERVATION_ID}"
        "_hanoi_300m_both_bh_mean_wi_none_results.json"
    ),
}
# 本文の図の変数を確かめる RQ1（衛星＋公開GISデータ・30 m・全域）の保存済み結果
# （scripts/reproducibility_targets.json の rq1_limited_roi_30m の reference_results と同じ）
DEFAULT_RQ1_RESULTS_JSON = (
    OUTPUT_ROOT
    / "limited"
    / PRIMARY_OBSERVATION_ID
    / f"dataset_limited_{PRIMARY_OBSERVATION_ID}_hanoi_30m_both_bh_mean_wi_none_results.json"
)
ROI_PATH = Path("data") / "gis" / "boundaries" / "hanoi" / "hanoi_ROI_EPSG4326.shp"
SURVEY_EXTENT_PATH = Path("data") / "gis" / "survey" / "hanoi_survey_extent.gpkg"

DEFAULT_OUTPUT_DIR = Path("images") / "results"
MAIN_FIGURE_NAME = "urban_parameters_main_300m.png"
ALL_FIGURE_NAME = "urban_parameters_all_300m.png"

# 本文の図の変数: 保存済みの RQ1（衛星＋公開GISデータ・30 m・全域）の平均絶対 SHAP の
# 上位 6 変数（作図時点の結果の順）。作図のたびに結果から選ぶと、結果の更新で本文の図の
# 変数が黙って変わるため、固定の一覧にし、作図時に結果の上位 6 変数と顔ぶれが一致するかを
# 確かめる（順は確かめない。3 位と 4 位は差が小さく、順位として読まないため）
MAIN_FEATURES: tuple[str, ...] = (
    "NDBI",
    "LULC_BUILT_COV",
    "ELEV_MEAN",
    "POP_DEN_WORLDPOP2020",
    "NDVI",
    "NTL_MEAN",
)
# 付録の図の変数の並び（第3章の説明変数の表の順）と、値を取るシナリオ。
# NDWI は衛星データのみでだけ用いるため、衛星データのみの有効セルから描く
ALL_FEATURES: tuple[tuple[str, str], ...] = (
    ("NDVI", LIMITED),
    ("NDBI", LIMITED),
    ("NDWI", SATELLITE_ONLY),
    ("ROAD_DEN", LIMITED),
    ("BUILD_COV", LIMITED),
    ("BUILD_DEN", LIMITED),
    ("BUILD_H_MEAN", LIMITED),
    ("ELEV_MEAN", LIMITED),
    ("LULC_WATER_COV", LIMITED),
    ("LULC_TREE_COV", LIMITED),
    ("LULC_BUILT_COV", LIMITED),
    ("LULC_RANGE_COV", LIMITED),
    ("LULC_WETLAND_COV", LIMITED),
    ("POP_DEN_WORLDPOP2020", LIMITED),
    ("NTL_MEAN", LIMITED),
)

# 変数の単位（第3章の説明変数の表に合わせる。単位の無い変数は空文字）
FEATURE_UNITS: dict[str, str] = {
    "NDVI": "",
    "NDBI": "",
    "NDWI": "",
    "ROAD_DEN": "m/ha",
    "BUILD_COV": "",
    "BUILD_DEN": "棟/ha",
    "BUILD_H_MEAN": "m",
    "ELEV_MEAN": "m",
    "LULC_WATER_COV": "",
    "LULC_TREE_COV": "",
    "LULC_BUILT_COV": "",
    "LULC_RANGE_COV": "",
    "LULC_WETLAND_COV": "",
    "POP_DEN_WORLDPOP2020": "人/ha",
    # 和文フォントに上付きの負号が無いため、数式の書式で描く
    "NTL_MEAN": r"nW$\cdot$cm$^{-2}\cdot$sr$^{-1}$",
}
# 色の範囲を 0〜1 に固定する変数（割合の変数。値の意味が範囲で決まっているため）
UNIT_INTERVAL_FEATURES = frozenset(
    {
        "BUILD_COV",
        "LULC_WATER_COV",
        "LULC_TREE_COV",
        "LULC_BUILT_COV",
        "LULC_RANGE_COV",
        "LULC_WETLAND_COV",
    }
)
# それ以外の変数の色の範囲（有効セルの値のパーセンタイル）。裾の長い分布で、少数の大きな
# 値に色の段階が占められないようにするため。範囲の外はカラーバーの矢印で示す
COLOR_PERCENTILES = (2.0, 98.0)

# 色: 1 色相の明→暗の順序の色ランプ（dataviz の既定パレットの青。step 100→700）
SEQUENTIAL_COLORS = (
    "#cce3fd",
    "#9dc8f7",
    "#6aabf1",
    "#338ced",
    "#2370cd",
    "#1757ac",
    "#0e3d7e",
)
SEQUENTIAL_CMAP = LinearSegmentedColormap.from_list("thesis_sequential_blue", SEQUENTIAL_COLORS)
# ROI の中で有効セルでない部分の色（値の色ランプと色相で区別できる無彩色）
NO_DATA_COLOR = "#d4d4d4"
# ROI と都心部の線（LST の分布図に合わせ、ROI は赤、都心部は黒）
ROI_EDGE_COLOR = "#e34948"
SURVEY_EDGE_COLOR = "#000000"
ROI_LINE_WIDTH = 0.6
SURVEY_LINE_WIDTH = 0.8
# 縮尺の棒の長さ（m）
SCALE_BAR_M = 10_000

# 図の大きさ（インチ）と並べ方（行, 列）
MAIN_LAYOUT = (2, 3)
MAIN_FIGSIZE = (6.3, 5.6)
ALL_LAYOUT = (4, 4)
ALL_FIGSIZE = (6.3, 7.6)


@dataclass(frozen=True)
class CellGrid:
    """セルの値を格子に並べた 2 次元の配列と、その範囲。

    Attributes:
        values: 値の配列（行は北から南、列は西から東。値の無いセルは NaN）。
        extent: 配列の外枠の座標（EPSG:5897。``imshow`` の ``extent`` の順で
            西端・東端・南端・北端）。
    """

    values: np.ndarray
    extent: tuple[float, float, float, float]


@dataclass(frozen=True)
class ColorScale:
    """1 つの変数の色の範囲。

    Attributes:
        vmin: 色ランプの最も明るい色に当てる値。
        vmax: 色ランプの最も暗い色に当てる値。
        extend: カラーバーの矢印（``neither``・``min``・``max``・``both``）。範囲の外の
            値があるかどうかで決める。
    """

    vmin: float
    vmax: float
    extend: str


def load_results(path: Path) -> dict[str, object]:
    """保存済みの分析結果 JSON を読む。

    Args:
        path: 結果 JSON のパス。
    Returns:
        結果の辞書。
    """
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def expected_population_size(results: Mapping[str, object], source: Path) -> int:
    """結果 JSON に記録された有効セルの数（抽出前の母数）を取る。

    Args:
        results: 結果の辞書。
        source: エラーメッセージに出す結果 JSON のパス。
    Returns:
        有効セルの数（``filter_dropout.stages.feature_complete``）。
    Raises:
        ValueError: 記録が無い場合。
    """
    try:
        return int(results["filter_dropout"]["stages"]["feature_complete"])
    except (KeyError, TypeError) as error:
        raise ValueError(f"{source} に有効セルの数の記録がありません") from error


def check_population_size(population: pd.DataFrame, expected: int, source: Path) -> None:
    """選んだ有効セルの数が、保存済み結果の母数と一致するかを確かめる。

    有効セルの条件の読み違いなどで、分析と違うセルを図に持ち込まないために止める
    （データセットそのものが結果と同じかは ``check_dataset_hash`` で確かめる）。

    Args:
        population: 選んだ有効セル。
        expected: 結果 JSON に記録された有効セルの数。
        source: エラーメッセージに出す結果 JSON のパス。
    Returns:
        None
    Raises:
        ValueError: 数が一致しない場合。
    """
    if len(population) != expected:
        raise ValueError(
            f"有効セルの数が保存済み結果と一致しません: {len(population)} セル"
            f"（結果 {expected} セル: {source}）。データセットと結果の対応を確かめてください"
        )


def check_dataset_hash(dataset_path: Path, results: Mapping[str, object], source: Path) -> None:
    """データセットが、保存済み結果を出したときの入力と同じファイルかを確かめる。

    結果 JSON の来歴（``provenance.inputs``）に記録された SHA-256 と、手元のデータセットの
    SHA-256 を比べる。結果を出した後にデータセットが作り直されていると、セルの数が同じでも
    値が違いうるため、図に分析と違う値を持ち込まないよう止める。

    Args:
        dataset_path: 手元のデータセットのパス。
        results: 結果の辞書。
        source: エラーメッセージに出す結果 JSON のパス。
    Returns:
        None
    Raises:
        ValueError: 来歴にデータセットの記録が無い場合、SHA-256 が一致しない場合。
        FileNotFoundError: データセットが無い場合。
    """
    recorded_path = str(results.get("dataset_path"))
    provenance = results.get("provenance")
    inputs = provenance.get("inputs", []) if isinstance(provenance, Mapping) else []
    recorded = [entry.get("sha256") for entry in inputs if entry.get("path") == recorded_path]
    if len(recorded) != 1 or not recorded[0]:
        raise ValueError(
            f"{source} の来歴にデータセットの SHA-256 の記録がありません: {recorded_path}"
        )
    actual = compute_file_sha256(dataset_path)
    if actual != recorded[0]:
        raise ValueError(
            f"データセットが保存済み結果の入力と一致しません（SHA-256 が異なる）: {dataset_path}。"
            "結果を出した後にデータセットが作り直されていないか確かめてください"
        )


def check_main_features(rq1_results: Mapping[str, object], source: Path) -> None:
    """本文の図の変数が、RQ1 の平均絶対 SHAP の上位 6 変数と同じ顔ぶれかを確かめる。

    順は確かめない（3 位と 4 位は差が小さく、順位として読まないため）。

    Args:
        rq1_results: RQ1（衛星＋公開GISデータ・30 m・全域）の結果の辞書。
        source: エラーメッセージに出す結果 JSON のパス。
    Returns:
        None
    Raises:
        ValueError: 平均絶対 SHAP の記録が無い場合、上位の顔ぶれが一致しない場合。
    """
    try:
        mean_abs_shap = dict(rq1_results["shap"]["mean_abs_shap"])
    except (KeyError, TypeError) as error:
        raise ValueError(f"{source} に平均絶対 SHAP の記録がありません") from error
    ranked = sorted(mean_abs_shap, key=lambda feature: mean_abs_shap[feature], reverse=True)
    top = set(ranked[: len(MAIN_FEATURES)])
    if top != set(MAIN_FEATURES):
        raise ValueError(
            f"本文の図の変数（MAIN_FEATURES）が RQ1 の上位 {len(MAIN_FEATURES)} 変数と"
            f"一致しません: 結果 {ranked[: len(MAIN_FEATURES)]}（{source}）。一覧を直してください"
        )


def load_valid_cells(scenario: str, results_path: Path, data_root: Path) -> pd.DataFrame:
    """保存済み結果の条件で、データセットから有効セルを選ぶ。

    有効セルの選び方は分析モジュールの関数をそのまま呼ぶ。条件（分析対象範囲・LST の
    有効画素率の下限・品質列・人口のソース・非 NULL を求める列）は結果 JSON の記録を使う。
    読む前に、データセットが結果を出したときの入力と同じファイルかを SHA-256 で確かめる。

    Args:
        scenario: ``satellite_only`` または ``limited``。
        results_path: 結果 JSON のパス。
        data_root: ``data/`` のあるチェックアウトのルート（結果 JSON に記録された
            データセットの相対パスの基準）。
    Returns:
        有効セルの ``lon``・``lat`` と、モデルに入れた説明変数の列。
    Raises:
        ValueError: シナリオが不正な場合、データセットが結果の入力と一致しない場合、
            有効セルの数が結果と一致しない場合。
        KeyError: 結果 JSON に必要な項目（データセットのパス・条件・変数）が無い場合。
        FileNotFoundError: データセットが無い場合。
    """
    if scenario not in (SATELLITE_ONLY, LIMITED):
        raise ValueError(f"対応していないシナリオです: {scenario}")
    results = load_results(results_path)
    dataset_path = data_root / str(results["dataset_path"])
    check_dataset_hash(dataset_path, results, results_path)
    analysis_area = str(results["analysis_area"])
    threshold = float(results["lst_valid_ratio_threshold"])
    mask_columns = tuple(results["required_mask_columns"])
    features = list(results["features"])
    if scenario == SATELLITE_ONLY:
        dataframe = analysis_rq3_satellite_only.load_scenario_dataset(dataset_path, analysis_area)
        population = analysis_rq3_satellite_only.build_valid_population(
            dataframe, threshold, mask_columns
        )
    else:
        dataframe = analysis_rq3_limited.load_scenario_dataset(
            dataset_path, list(results["population_sources"]), analysis_area
        )
        population = analysis_rq3_limited.build_valid_population(
            dataframe, list(results["filter_columns"]), threshold, mask_columns
        ).population
    check_population_size(population, expected_population_size(results, results_path), results_path)
    logger.info("%s の有効セル: %d セル（%s）", scenario, len(population), dataset_path.name)
    return population[["lon", "lat", *features]].reset_index(drop=True)


def cells_to_grid(
    lon: np.ndarray,
    lat: np.ndarray,
    values: np.ndarray,
    cell_size_m: float = CELL_SIZE_M,
    tolerance_m: float = GRID_SNAP_TOLERANCE_M,
) -> CellGrid:
    """セル中心の経緯度と値を、格子の 2 次元の配列に並べる。

    経緯度を EPSG:5897 に変換し、セルの一辺で割って行・列の番号に丸める。格子の原点は
    セル中心の座標から求める（中心は原点からセルの一辺の半分だけずれた位置にある）。

    Args:
        lon: セル中心の経度（EPSG:4326）。
        lat: セル中心の緯度（EPSG:4326）。
        values: セルの値。
        cell_size_m: セルの一辺（m）。
        tolerance_m: セル中心が格子の中心から離れてよい量（m）。
    Returns:
        ``CellGrid``。
    Raises:
        ValueError: セルが無い場合、セル中心が格子に乗らない場合（解像度の取り違えなど）、
            同じセルが重複する場合。
    """
    if len(values) == 0:
        raise ValueError("描くセルがありません")
    transformer = Transformer.from_crs(WGS84_CRS, GRID_CRS, always_xy=True)
    x, y = transformer.transform(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
    half = cell_size_m / 2.0
    col_float = (x - half) / cell_size_m
    row_float = (y - half) / cell_size_m
    cols = np.round(col_float).astype(np.int64)
    rows = np.round(row_float).astype(np.int64)
    offset = np.maximum(np.abs(col_float - cols), np.abs(row_float - rows)) * cell_size_m
    if offset.max() > tolerance_m:
        raise ValueError(
            f"セル中心が {cell_size_m} m の格子に乗りません（最大 {offset.max():.3f} m のずれ）"
        )
    col_min, col_max = cols.min(), cols.max()
    row_min, row_max = rows.min(), rows.max()
    grid = np.full((row_max - row_min + 1, col_max - col_min + 1), np.nan)
    # 配列の行は北（座標の大きい側）から並べる
    grid_rows = row_max - rows
    grid_cols = cols - col_min
    if pd.Series(grid_rows * grid.shape[1] + grid_cols).duplicated().any():
        raise ValueError("同じセルが重複しています")
    grid[grid_rows, grid_cols] = np.asarray(values, dtype=float)
    extent = (
        float(col_min * cell_size_m),
        float((col_max + 1) * cell_size_m),
        float(row_min * cell_size_m),
        float((row_max + 1) * cell_size_m),
    )
    return CellGrid(values=grid, extent=extent)


def color_scale(feature: str, values: np.ndarray) -> ColorScale:
    """変数の色の範囲を決める。

    割合の変数は 0〜1 に固定し、それ以外は有効セルの値の 2〜98 パーセンタイルで切る。

    Args:
        feature: 列名。
        values: 有効セルの値。
    Returns:
        ``ColorScale``。
    Raises:
        ValueError: 値が無い場合、または範囲の幅が 0 の場合（色を付けられないため）。
    """
    finite = np.asarray(values, dtype=float)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        raise ValueError(f"{feature} に値がありません")
    if feature in UNIT_INTERVAL_FEATURES:
        vmin, vmax = 0.0, 1.0
    else:
        low, high = np.percentile(finite, COLOR_PERCENTILES)
        vmin, vmax = float(low), float(high)
    if not vmax > vmin:
        raise ValueError(f"{feature} の色の範囲の幅が 0 です: {vmin}〜{vmax}")
    below = bool((finite < vmin).any())
    above = bool((finite > vmax).any())
    extend = {(False, False): "neither", (True, False): "min", (False, True): "max"}.get(
        (below, above), "both"
    )
    return ColorScale(vmin=vmin, vmax=vmax, extend=extend)


def panel_title(feature: str) -> str:
    """小さな地図の題目（変数の日本語名と単位）を作る。

    Args:
        feature: 列名。
    Returns:
        題目の文字列。
    Raises:
        KeyError: 日本語名か単位の対応表に無い列名の場合。
    """
    label = feature_label(feature)
    if feature not in FEATURE_UNITS:
        raise KeyError(f"単位の対応表に無い列です: {feature}（FEATURE_UNITS に追加してください）")
    unit = FEATURE_UNITS[feature]
    return f"{label}（{unit}）" if unit else label


def _draw_scale_bar(ax: Axes, extent: tuple[float, float, float, float]) -> None:
    """地図の左下に縮尺の棒を描く。

    Args:
        ax: 描く先の軸。
        extent: 地図の範囲（西端・東端・南端・北端。m）。
    Returns:
        None
    """
    west, east, south, north = extent
    x0 = west + 0.05 * (east - west)
    y0 = south + 0.05 * (north - south)
    ax.plot([x0, x0 + SCALE_BAR_M], [y0, y0], color="#000000", linewidth=1.5)
    ax.text(
        x0 + SCALE_BAR_M / 2,
        y0 + 0.015 * (north - south),
        f"{SCALE_BAR_M // 1000} km",
        ha="center",
        va="bottom",
        fontsize=6,
    )


def draw_panel(
    ax: Axes,
    feature: str,
    cells: pd.DataFrame,
    roi: gpd.GeoDataFrame,
    survey: gpd.GeoDataFrame | None,
    show_scale_bar: bool,
) -> None:
    """1 つの変数の分布を、ROI の中に描く。

    ROI の内側をまず無彩色で塗り、その上に有効セルの値を色で重ねる。有効セルでない
    部分（LST の欠測域など）は無彩色のまま残る。

    Args:
        ax: 描く先の軸。
        feature: 列名。
        cells: 有効セル（``lon``・``lat`` と変数の列）。
        roi: ROI（EPSG:5897）。
        survey: 都心部の範囲（EPSG:5897）。``None`` なら描かない。
        show_scale_bar: 縮尺の棒を描くかどうか。
    Returns:
        None
    """
    grid = cells_to_grid(
        cells["lon"].to_numpy(), cells["lat"].to_numpy(), cells[feature].to_numpy()
    )
    scale = color_scale(feature, cells[feature].to_numpy())
    # 重ねる順: ROI の塗り（有効セル外）→ セルの値 → ROI・都心部の線
    roi.plot(ax=ax, color=NO_DATA_COLOR, linewidth=0, zorder=1)
    image = ax.imshow(
        grid.values,
        extent=grid.extent,
        origin="upper",
        cmap=SEQUENTIAL_CMAP,
        vmin=scale.vmin,
        vmax=scale.vmax,
        interpolation="nearest",
        zorder=2,
    )
    roi.boundary.plot(ax=ax, color=ROI_EDGE_COLOR, linewidth=ROI_LINE_WIDTH, zorder=3)
    if survey is not None:
        survey.boundary.plot(ax=ax, color=SURVEY_EDGE_COLOR, linewidth=SURVEY_LINE_WIDTH, zorder=4)
    west, south, east, north = roi.total_bounds
    ax.set_xlim(west, east)
    ax.set_ylim(south, north)
    # 縦横比は軸の枠で合わせる（範囲を固定したまま枠を縮める。全パネルで範囲が同じため、
    # 枠の大きさもそろう）
    ax.set_aspect("equal", adjustable="box")
    ax.set_axis_off()
    # y を明示して題目の自動の位置調整を止め、同じ行の題目の高さをそろえる
    ax.set_title(panel_title(feature), fontsize=8, pad=2, y=1.0)
    colorbar = ax.figure.colorbar(
        image, ax=ax, orientation="horizontal", fraction=0.05, pad=0.02, extend=scale.extend
    )
    colorbar.ax.tick_params(labelsize=6, length=2)
    colorbar.outline.set_linewidth(0.4)
    if show_scale_bar:
        _draw_scale_bar(ax, (west, east, south, north))


def _legend_handles(with_survey: bool) -> list[object]:
    """図の凡例の項目（ROI・都心部・有効セル外）を作る。

    Args:
        with_survey: 都心部の線を凡例に入れるかどうか。
    Returns:
        凡例の項目。
    """
    handles: list[object] = [
        Line2D([], [], color=ROI_EDGE_COLOR, linewidth=ROI_LINE_WIDTH * 2, label="ROI"),
    ]
    if with_survey:
        handles.append(
            Line2D([], [], color=SURVEY_EDGE_COLOR, linewidth=SURVEY_LINE_WIDTH, label="都心部")
        )
    handles.append(Patch(facecolor=NO_DATA_COLOR, edgecolor="none", label="有効セル外"))
    return handles


def build_parameter_figure(
    panels: Sequence[tuple[str, pd.DataFrame]],
    layout: tuple[int, int],
    figsize: tuple[float, float],
    roi: gpd.GeoDataFrame,
    survey: gpd.GeoDataFrame | None = None,
) -> Figure:
    """変数ごとの小さな地図を並べた図を作る。

    Args:
        panels: （列名, その変数の有効セル）の並び。図に並べる順。
        layout: 並べ方（行, 列）。
        figsize: 図の大きさ（インチ）。
        roi: ROI（EPSG:5897）。
        survey: 都心部の範囲（EPSG:5897）。``None`` なら描かない。
    Returns:
        図。
    Raises:
        ValueError: 変数の数が並べ方の枠より多い場合、有効セルの表に変数の列が無い場合。
    """
    n_rows, n_cols = layout
    if len(panels) > n_rows * n_cols:
        raise ValueError(f"変数が {len(panels)} 個あり、{n_rows} × {n_cols} の枠に収まりません")
    # モデルに入れていない変数を描かないため、有効セルの表（結果 JSON の features の列だけを
    # 持つ）に列が無ければ止める
    missing = [feature for feature, cells in panels if feature not in cells.columns]
    if missing:
        raise ValueError(
            f"有効セルの表に無い変数です（モデルに入れた変数か確かめてください）: {missing}"
        )
    fig, axes = plt.subplots(n_rows, n_cols, figsize=figsize, squeeze=False)
    flat_axes = axes.ravel()
    for index, (feature, cells) in enumerate(panels):
        draw_panel(flat_axes[index], feature, cells, roi, survey, show_scale_bar=index == 0)
    for ax in flat_axes[len(panels) :]:
        ax.set_axis_off()
    fig.legend(
        handles=_legend_handles(survey is not None),
        loc="lower center",
        ncol=3,
        fontsize=7,
        frameon=False,
    )
    fig.tight_layout(rect=(0, 0.04, 1, 1), h_pad=2.0, w_pad=0.4)
    return fig


def load_boundary(path: Path) -> gpd.GeoDataFrame:
    """境界のベクタを読み、グリッドの座標系（EPSG:5897）にそろえる。

    Args:
        path: ベクタのパス。
    Returns:
        EPSG:5897 の GeoDataFrame。
    Raises:
        ValueError: 座標系が設定されていない場合（取り違えた変換を黙って行わないため）。
    """
    boundary = gpd.read_file(path)
    if boundary.crs is None:
        raise ValueError(f"座標系が設定されていません: {path}")
    return boundary.to_crs(GRID_CRS)


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解析する。

    Args:
        argv: 引数のリスト。``None`` なら ``sys.argv`` を使う。
    Returns:
        解析済み引数。
    """
    parser = argparse.ArgumentParser(
        description="保存済みのデータセットから説明変数の分布図を描く。"
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=PROJECT_ROOT,
        help="data/ のあるチェックアウトのルート（入力はここから読む）",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="図の出力先（リポジトリルート基準の相対パス可）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> list[Path]:
    """有効セルを読み、本文と付録の分布図を保存する。

    Args:
        argv: 引数のリスト。``None`` なら ``sys.argv`` を使う。
    Returns:
        保存した図のパス。
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    # 画面の無い環境でも描画できるようにする。テストからも import されるモジュールのため、
    # 最上位ではなく main() の中で設定する（CodingRule.md 5.2）
    matplotlib.use("Agg")
    args = parse_arguments(argv)
    data_root = args.data_root.resolve()
    logger.info("和文フォント: %s", configure_fonts())
    rq1_path = data_root / DEFAULT_RQ1_RESULTS_JSON
    check_main_features(load_results(rq1_path), rq1_path)
    cells = {
        scenario: load_valid_cells(scenario, data_root / path, data_root)
        for scenario, path in DEFAULT_RESULTS_JSONS.items()
    }
    roi = load_boundary(data_root / ROI_PATH)
    survey = load_boundary(data_root / SURVEY_EXTENT_PATH)
    main_panels = [(feature, cells[LIMITED]) for feature in MAIN_FEATURES]
    all_panels = [(feature, cells[scenario]) for feature, scenario in ALL_FEATURES]
    figures = [
        (
            build_parameter_figure(main_panels, MAIN_LAYOUT, MAIN_FIGSIZE, roi, survey),
            MAIN_FIGURE_NAME,
        ),
        (build_parameter_figure(all_panels, ALL_LAYOUT, ALL_FIGSIZE, roi), ALL_FIGURE_NAME),
    ]
    saved = [save_figure(fig, args.output_dir / name) for fig, name in figures]
    for path in saved:
        logger.info("図を保存しました: %s", path)
    return saved


if __name__ == "__main__":
    main()
