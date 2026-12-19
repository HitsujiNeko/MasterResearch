"""オープンな標高データ（DEM）4 種を、測量GISの標高点と直接比べるスクリプト。

標高点は `merge_DH.gpkg` の 2 種類の地物から作る。

- 標高値: Level 8 の注記（点）の `Text`（m。小数点はカンマ）
- 位置: 対応する Level 7 の円（`Type` 15）の中心。測った地点を表す記号とみられる
  （集計と目視からの推定で、作成者には確認していない）

注記と円は、互いに最寄りで、距離が上限（既定 15 m）以内の組だけを使う。
差は「DEM − 標高点」とし、正の値は DEM の方が高いことを表す。

比較の条件:

- `circle_center`（主）: 円の中心の位置で、DEM を双線形補間で読む
- `note_position`: 同じ組の、注記の位置で読む
- `bshorizon_extent`: 円の中心のうち、標高点から補間した DEM（BSHorizon）の範囲内だけを使う
- `nearest`: 円の中心の位置で、DEM を最近傍で読む

どの条件でも、4 種の DEM すべてで値が得られた点だけを使い、点の集合をそろえる。

高さの基準は DEM と標高点で違う（標高点は Hòn Dấu、DEM は EGM2008 または EGM96）。
主な結果では補正しない。標高点の基準と世界共通の基準の差の目安（文献値）を使った補正後の値は、
EGM2008 を基準とする DEM に限って別に残す。一定の差を引いても標準偏差と相関は変わらない。

水平位置のずれの確認として、点を格子状にずらしたときの相関も残す。

実行例:
    python -m src.analysis.compare_dem_to_spot_heights
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from pyproj import Transformer
from scipy.ndimage import map_coordinates
from scipy.spatial import cKDTree

from src.common.log_setup import configure_logging
from src.common.paired_stats import build_paired_statistics
from src.common.paths import (
    prepare_output_path,
    resolve_existing_path,
    to_project_relative_string,
)
from src.common.summary import build_provenance, save_summary
from src.common.survey_gis import SURVEY_CRS, read_survey_layer

logger = logging.getLogger(__name__)

SCRIPT_NAME = "src.analysis.compare_dem_to_spot_heights"

DEFAULT_SPOT_HEIGHT_PATH = Path("data/gis/survey/merge_DH.gpkg")
DEFAULT_BSHORIZON_PATH = Path("data/gis/dem/bshorizon/DEM_10m_m05_a100_M200.tif")
DEFAULT_SUMMARY_PATH = Path("data/output/dem_comparison/dem_vs_spot_heights.json")

# 標高値の注記（Level 8 の文字要素）と、標高点の記号の円（Level 7 の楕円要素）
NOTE_LEVEL = 8
NOTE_TYPE = 17
CIRCLE_LEVEL = 7
CIRCLE_TYPE = 15

# 注記と円を対応づける距離の上限（m）。この距離ちょうどの組は使う
DEFAULT_MAX_PAIR_DISTANCE_M = 15.0
# 重複の判定で座標を丸める桁（cm 単位）
DUPLICATE_COORDINATE_DECIMALS = 2

# 水平位置の確認で、点をずらす間隔（m）と、片側にずらす回数
SHIFT_STEP_M = 30.0
SHIFT_STEPS_PER_SIDE = 2

GLOBAL_DATUM = "EGM2008"
# 標高点の基準（Hòn Dấu）で測った高さは、世界共通の基準（W0 = 62,636,853.4 m2/s2）の高さより
# この値だけ小さいとみられる（向きは下の出典の W0 の値と式から導いた）。
# EGM2008 に対するハノイ付近の値ではないため、補正の目安にとどめる
DEFAULT_DATUM_OFFSET_M = 0.705
DATUM_OFFSET_SOURCE = (
    "Vu et al. (2020), Remote Sensing 12(5), 817, Table 2: "
    "ベトナム北東部（東経 105 度超・北緯 20 度超）の GNSS/水準測量 190 点の平均"
    "（標準偏差 0.077 m）。"
    "重力準ジオイド GEOID_LSC に対する値であり、EGM2008 に対する値ではない"
)
CUSTOM_DATUM_OFFSET_SOURCE = "実行時に指定した値（既定値の出典とは別。出典は記録していない）"

# 補間方法の名前と、scipy の補間の次数
INTERPOLATION_ORDERS: dict[str, int] = {"nearest": 0, "bilinear": 1}
# 補間方法の名前と、外周の画素の中心より外側の扱い。最近傍は画素の端まで値を読み、
# 双線形は周りの 4 画素がそろわないため NaN にする
INTERPOLATION_EDGE_MODES: dict[str, str] = {"nearest": "grid-constant", "bilinear": "constant"}

PRIMARY_CONDITION = "circle_center"


@dataclass(frozen=True)
class DemSource:
    """比較する DEM の定義。

    Attributes:
        key: 結果 JSON のキー。
        path: GeoTIFF のパス。
        vertical_datum: 高さの基準。
    """

    key: str
    path: Path
    vertical_datum: str


DEM_SOURCES: tuple[DemSource, ...] = (
    DemSource("fabdem", Path("data/gis/dem/fabdem/fabdem_hanoi_dem.tif"), "EGM2008"),
    DemSource("nasadem", Path("data/gis/dem/nasadem/nasadem_hanoi_dem.tif"), "EGM96"),
    DemSource("srtmgl1", Path("data/gis/dem/srtmgl1/srtmgl1_hanoi_dem.tif"), "EGM96"),
    DemSource(
        "copernicus_glo30",
        Path("data/gis/dem/copernicus_glo30/copernicus_glo30_hanoi_dem.tif"),
        "EGM2008",
    ),
)


@dataclass(frozen=True)
class RasterGrid:
    """点の位置の値を読むために、メモリに載せたラスタ。

    Attributes:
        values: 1 バンド目の値（nodata は NaN）。
        transform: 画素の列・行から座標への変換。
        crs: ラスタの CRS。
    """

    values: np.ndarray
    transform: rasterio.Affine
    crs: str


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解釈する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。

    Returns:
        解析済み引数。
    """
    parser = argparse.ArgumentParser(description="DEM 4 種を測量GISの標高点と比べる。")
    parser.add_argument(
        "--spot-height-path",
        type=Path,
        default=DEFAULT_SPOT_HEIGHT_PATH,
        help="標高点を含む測量GIS（merge_DH.gpkg）のパス",
    )
    parser.add_argument(
        "--bshorizon-path",
        type=Path,
        default=DEFAULT_BSHORIZON_PATH,
        help="範囲の絞り込みに使う BSHorizon DEM のパス",
    )
    parser.add_argument(
        "--summary-path", type=Path, default=DEFAULT_SUMMARY_PATH, help="結果 JSON の出力先"
    )
    parser.add_argument(
        "--max-pair-distance",
        type=float,
        default=DEFAULT_MAX_PAIR_DISTANCE_M,
        help="注記と円を対応づける距離の上限（m）",
    )
    parser.add_argument(
        "--datum-offset",
        type=float,
        default=DEFAULT_DATUM_OFFSET_M,
        help="標高点の値に足して世界共通の基準に直す量の目安（m）",
    )
    return parser.parse_args(argv)


def parse_height_text(texts: pd.Series) -> pd.Series:
    """標高値の注記の文字列を数値（m）にする。

    Args:
        texts: 注記の `Text`（小数点はカンマまたはドット）。

    Returns:
        標高値。

    Raises:
        ValueError: 空、または数値にできない注記がある場合（黙って捨てないため）。
    """
    heights = pd.to_numeric(texts.str.strip().str.replace(",", ".", regex=False), errors="coerce")
    invalid = ~np.isfinite(heights)
    if invalid.any():
        examples = texts[invalid].head(5).tolist()
        raise ValueError(
            f"標高値にできない注記が {int(invalid.sum())} 件あります（例: {examples}）"
        )
    return heights.astype(np.float64)


def drop_duplicate_points(points: pd.DataFrame, key_columns: list[str]) -> pd.DataFrame:
    """座標を cm 単位に丸めて同じになる点を、先頭の 1 件だけ残して除く。

    Args:
        points: `x`・`y`（m）の列を持つ表。
        key_columns: 座標のほかに、同じ値であることを重複の条件とする列。

    Returns:
        重複を除き、行番号を振り直した表。
    """
    keys = points[["x", "y"]].round(DUPLICATE_COORDINATE_DECIMALS).join(points[key_columns])
    return points.loc[~keys.duplicated()].reset_index(drop=True)


def extract_notes(layer: gpd.GeoDataFrame) -> pd.DataFrame:
    """標高値の注記の位置と値を取り出す。

    Args:
        layer: 測量GISの DH レイヤ。

    Returns:
        `x`・`y`（m。EPSG:5897）と `height`（m）の表。
    """
    notes = layer[
        (layer["Level"] == NOTE_LEVEL)
        & (layer["Type"] == NOTE_TYPE)
        & (layer.geometry.geom_type == "Point")
    ]
    return pd.DataFrame(
        {
            "x": notes.geometry.x.to_numpy(),
            "y": notes.geometry.y.to_numpy(),
            "height": parse_height_text(notes["Text"]).to_numpy(),
        }
    )


def extract_circle_centers(layer: gpd.GeoDataFrame) -> pd.DataFrame:
    """標高点の記号の円の中心を取り出す。

    Args:
        layer: 測量GISの DH レイヤ。

    Returns:
        `x`・`y`（m。EPSG:5897）の表。円の外接矩形の中心とする。
    """
    circles = layer[(layer["Level"] == CIRCLE_LEVEL) & (layer["Type"] == CIRCLE_TYPE)]
    bounds = circles.geometry.bounds
    return pd.DataFrame(
        {
            "x": ((bounds["minx"] + bounds["maxx"]) / 2).to_numpy(),
            "y": ((bounds["miny"] + bounds["maxy"]) / 2).to_numpy(),
        }
    )


def pair_notes_with_circles(
    notes: pd.DataFrame, circles: pd.DataFrame, max_distance: float
) -> tuple[pd.DataFrame, dict[str, int]]:
    """注記と円を、互いに最寄りで距離が上限以内の組に対応づける。

    Args:
        notes: 重複を除いた注記（`x`・`y`・`height`）。
        circles: 重複を除いた円の中心（`x`・`y`）。
        max_distance: 対応づける距離の上限（m）。この距離ちょうどの組は使う。

    Returns:
        組の表（`height`、円の中心 `circle_x`・`circle_y`、注記の位置 `note_x`・`note_y`、
        `distance`）と、互いに最寄りの組の数・距離の上限で除いた組の数。

    Raises:
        ValueError: 注記または円が 1 件も無い場合、組が 1 つも残らない場合。
    """
    if notes.empty or circles.empty:
        raise ValueError(f"注記（{len(notes)} 件）または円（{len(circles)} 件）がありません。")
    note_xy = notes[["x", "y"]].to_numpy()
    circle_xy = circles[["x", "y"]].to_numpy()
    distances, circle_index = cKDTree(circle_xy).query(note_xy)
    _, note_index = cKDTree(note_xy).query(circle_xy)
    is_mutual = note_index[circle_index] == np.arange(len(notes))
    is_used = is_mutual & (distances <= max_distance)
    if not is_used.any():
        raise ValueError(f"{max_distance} m 以内で互いに最寄りの注記と円の組がありません。")

    used_circles = circle_xy[circle_index[is_used]]
    pairs = pd.DataFrame(
        {
            "height": notes["height"].to_numpy()[is_used],
            "circle_x": used_circles[:, 0],
            "circle_y": used_circles[:, 1],
            "note_x": note_xy[is_used, 0],
            "note_y": note_xy[is_used, 1],
            "distance": distances[is_used],
        }
    )
    counts = {
        "mutual_nearest_pairs": int(is_mutual.sum()),
        "pairs_over_max_distance": int((is_mutual & ~is_used).sum()),
        "used_pairs": len(pairs),
    }
    return pairs, counts


def build_spot_heights(
    layer: gpd.GeoDataFrame, max_distance: float
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """DH レイヤから標高点を作り、各段階の件数を数える。

    対応づけの前に重複を除く。同じ位置に注記や円が 2 つあると、どちらが最寄りに
    選ばれるかが並び順で変わり、組が成り立たなくなることがあるためである。

    Args:
        layer: 測量GISの DH レイヤ。
        max_distance: 注記と円を対応づける距離の上限（m）。

    Returns:
        標高点の表（`pair_notes_with_circles` の組）と、件数・距離の記録。
    """
    notes = extract_notes(layer)
    circles = extract_circle_centers(layer)
    unique_notes = drop_duplicate_points(notes, ["height"])
    unique_circles = drop_duplicate_points(circles, [])
    pairs, pair_counts = pair_notes_with_circles(unique_notes, unique_circles, max_distance)
    record = {
        "notes": len(notes),
        "duplicate_notes_removed": len(notes) - len(unique_notes),
        "circles": len(circles),
        "duplicate_circles_removed": len(circles) - len(unique_circles),
        **pair_counts,
        "pair_distance_m": {
            "median": float(pairs["distance"].median()),
            "p95": float(pairs["distance"].quantile(0.95)),
            "max": float(pairs["distance"].max()),
        },
    }
    return pairs, record


def read_raster_grid(path: Path) -> RasterGrid:
    """ラスタの 1 バンド目を、nodata を NaN にして読む。

    Args:
        path: GeoTIFF のパス。

    Returns:
        値・変換・CRS。

    Raises:
        ValueError: CRS が無い場合。
    """
    with rasterio.open(path) as source:
        if source.crs is None:
            raise ValueError(f"ラスタの CRS が未定義です: {path}")
        values = source.read(1, masked=True).astype(np.float64).filled(np.nan)
        return RasterGrid(values, source.transform, source.crs.to_string())


def sample_raster(grid: RasterGrid, x: np.ndarray, y: np.ndarray, resampling: str) -> np.ndarray:
    """点の位置のラスタの値を読む。

    Args:
        grid: 読むラスタ。
        x: 点の x 座標（EPSG:5897）。
        y: 点の y 座標（EPSG:5897）。
        resampling: `bilinear`（周りの 4 画素の中心からの双線形補間）または `nearest`。

    Returns:
        各点の値。範囲外の点と、補間に使う画素に nodata を含む点は NaN。双線形補間では、
        外周の画素の中心より外側の点も NaN。
    """
    transformer = Transformer.from_crs(SURVEY_CRS, grid.crs, always_xy=True)
    raster_x, raster_y = transformer.transform(x, y)
    columns, rows = ~grid.transform * (np.asarray(raster_x), np.asarray(raster_y))
    # 変換の原点は画素の左上の角のため、画素の中心が整数になるよう 0.5 ずらす
    coordinates = np.vstack([rows - 0.5, columns - 0.5])
    return map_coordinates(
        grid.values,
        coordinates,
        order=INTERPOLATION_ORDERS[resampling],
        mode=INTERPOLATION_EDGE_MODES[resampling],
        cval=np.nan,
    )


def calculate_difference_statistics(dem: np.ndarray, spot: np.ndarray) -> dict[str, Any]:
    """「DEM − 標高点」の差の統計を求める。

    Args:
        dem: DEM の値（m）。
        spot: 標高点の値（m。同じ長さ）。

    Returns:
        差の平均・中央値・MAE・RMSE・標準偏差（母標準偏差）・分位点・最小・最大と、相関係数。
        相関を定義できない場合は None。
    """
    paired = build_paired_statistics(reference_values=spot, comparison_values=dem)
    differences = dem - spot
    return {
        "mean_difference": paired["mean_bias"],
        "median_difference": paired["median_bias"],
        "mae": paired["mean_absolute_error"],
        "rmse": paired["root_mean_squared_error"],
        "std_difference": float(np.std(differences)),
        "p05_difference": float(np.percentile(differences, 5)),
        "p95_difference": float(np.percentile(differences, 95)),
        "min_difference": float(np.min(differences)),
        "max_difference": float(np.max(differences)),
        "correlation": paired["pearson_r"],
    }


class NoCommonPointError(ValueError):
    """すべての DEM で値が得られた標高点が無いときの例外。"""


def compare_at_points(
    grids: Mapping[str, RasterGrid],
    heights: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    resampling: str,
) -> dict[str, Any]:
    """すべての DEM で値が得られた点だけを使い、DEM ごとの差の統計を求める。

    Args:
        grids: DEM のキーとラスタ。
        heights: 標高点の値（m）。
        x: 読む位置の x 座標（EPSG:5897）。
        y: 読む位置の y 座標（EPSG:5897）。
        resampling: `bilinear` または `nearest`。

    Returns:
        点の数・DEM ごとに値が無かった点の数・標高点の値の統計・DEM ごとの差の統計。

    Raises:
        NoCommonPointError: すべての DEM で値が得られた点が無い場合。
    """
    sampled = {key: sample_raster(grid, x, y, resampling) for key, grid in grids.items()}
    is_valid = np.logical_and.reduce([np.isfinite(values) for values in sampled.values()])
    if not is_valid.any():
        raise NoCommonPointError("すべての DEM で値が得られた標高点がありません。")
    spot = heights[is_valid]
    return {
        "resampling": resampling,
        "candidate_point_count": int(heights.size),
        "point_count": int(is_valid.sum()),
        "points_without_value": {
            key: int(np.count_nonzero(~np.isfinite(values))) for key, values in sampled.items()
        },
        "spot_height": {
            "mean": float(np.mean(spot)),
            "std": float(np.std(spot)),
            "min": float(np.min(spot)),
            "max": float(np.max(spot)),
        },
        "dems": {
            key: calculate_difference_statistics(values[is_valid], spot)
            for key, values in sampled.items()
        },
    }


def compare_conditions(
    grids: Mapping[str, RasterGrid], spots: pd.DataFrame, bshorizon: RasterGrid
) -> dict[str, dict[str, Any]]:
    """位置・補間方法・範囲を変えた 4 つの条件で比べる。

    Args:
        grids: DEM のキーとラスタ。
        spots: 標高点（`pair_notes_with_circles` の組）。
        bshorizon: 範囲の絞り込みに使う BSHorizon DEM。

    Returns:
        条件の名前と、説明を付けた比較の結果。
    """
    inside = np.isfinite(
        sample_raster(
            bshorizon, spots["circle_x"].to_numpy(), spots["circle_y"].to_numpy(), "nearest"
        )
    )
    # 条件の名前 → 説明・使う点・位置の列の接頭辞・補間方法
    settings: dict[str, tuple[str, pd.DataFrame, str, str]] = {
        PRIMARY_CONDITION: ("円の中心・双線形補間（主な結果）", spots, "circle", "bilinear"),
        "note_position": ("注記の位置・双線形補間", spots, "note", "bilinear"),
        "bshorizon_extent": (
            "円の中心・双線形補間・BSHorizon DEM の範囲内の点だけ",
            spots.loc[inside],
            "circle",
            "bilinear",
        ),
        "nearest": ("円の中心・最近傍", spots, "circle", "nearest"),
    }
    return {
        name: {
            "description": description,
            **compare_at_points(
                grids,
                points["height"].to_numpy(),
                points[f"{prefix}_x"].to_numpy(),
                points[f"{prefix}_y"].to_numpy(),
                resampling,
            ),
        }
        for name, (description, points, prefix, resampling) in settings.items()
    }


def compare_with_datum_offset(
    grids: Mapping[str, RasterGrid],
    spots: pd.DataFrame,
    dem_sources: tuple[DemSource, ...],
    datum_offset: float,
) -> dict[str, Any]:
    """標高点の値に基準の差の目安を足し、EGM2008 を基準とする DEM と比べる。

    点の集合を主な結果とそろえるため、すべての DEM で値が得られた点を使う。

    Args:
        grids: DEM のキーとラスタ。
        spots: 標高点（円の中心を使う）。
        dem_sources: 比較する DEM の定義。
        datum_offset: 標高点の値に足す量（m）。

    Returns:
        足した量・出典・点の数と、EGM2008 を基準とする DEM の差の統計。
    """
    result = compare_at_points(
        grids,
        spots["height"].to_numpy() + datum_offset,
        spots["circle_x"].to_numpy(),
        spots["circle_y"].to_numpy(),
        "bilinear",
    )
    is_default_offset = datum_offset == DEFAULT_DATUM_OFFSET_M
    return {
        "offset_added_to_spot_heights_m": datum_offset,
        "offset_source": DATUM_OFFSET_SOURCE if is_default_offset else CUSTOM_DATUM_OFFSET_SOURCE,
        "condition": PRIMARY_CONDITION,
        "point_count": result["point_count"],
        "dems": {
            source.key: result["dems"][source.key]
            for source in dem_sources
            if source.vertical_datum == GLOBAL_DATUM
        },
    }


def check_horizontal_shift(
    grids: Mapping[str, RasterGrid], spots: pd.DataFrame
) -> dict[str, dict[str, Any]]:
    """点を格子状にずらし、DEM ごとの相関が最大になるずれを求める。

    座標の変換に大きなずれがあれば、ずらさない位置以外で相関が最大になる。

    Args:
        grids: DEM のキーとラスタ。
        spots: 標高点（円の中心を使う）。

    Returns:
        DEM ごとの、相関が最大になるずれ（東・北を正とする m）と、すべてのずれの相関。
        値が得られる点が無いずれの相関は None とし、どのずれでも相関を定義できない場合は、
        相関が最大になるずれも None とする。
    """
    steps = np.arange(-SHIFT_STEPS_PER_SIDE, SHIFT_STEPS_PER_SIDE + 1) * SHIFT_STEP_M
    heights = spots["height"].to_numpy()
    correlations: dict[str, list[dict[str, float | None]]] = {key: [] for key in grids}
    for north in steps:
        for east in steps:
            try:
                statistics = compare_at_points(
                    grids,
                    heights,
                    spots["circle_x"].to_numpy() + east,
                    spots["circle_y"].to_numpy() + north,
                    "bilinear",
                )["dems"]
            except NoCommonPointError:
                # 狭い DEM では、ずらすと全点が範囲の外に出ることがある
                statistics = {}
            for key, rows in correlations.items():
                correlation = statistics[key]["correlation"] if statistics else None
                rows.append(
                    {
                        "east_m": float(east),
                        "north_m": float(north),
                        "correlation": correlation,
                    }
                )
    return {
        key: {
            # 相関を定義できない（None）ずれは、最大の候補にしない
            "best": max(
                (row for row in rows if row["correlation"] is not None),
                key=lambda row: row["correlation"],
                default=None,
            ),
            "all": rows,
        }
        for key, rows in correlations.items()
    }


def run_comparison(
    spot_height_path: Path,
    bshorizon_path: Path,
    summary_path: Path,
    max_pair_distance: float = DEFAULT_MAX_PAIR_DISTANCE_M,
    datum_offset: float = DEFAULT_DATUM_OFFSET_M,
    dem_sources: tuple[DemSource, ...] = DEM_SOURCES,
) -> dict[str, Any]:
    """比較の全体を実行し、結果 JSON を保存する。

    Args:
        spot_height_path: 標高点を含む測量GISのパス。
        bshorizon_path: BSHorizon DEM のパス。
        summary_path: 結果 JSON の出力先。
        max_pair_distance: 注記と円を対応づける距離の上限（m）。
        datum_offset: 標高点の値に足して世界共通の基準に直す量の目安（m）。
        dem_sources: 比較する DEM。

    Returns:
        保存した結果。
    """
    spot_path = resolve_existing_path(spot_height_path)
    extent_path = resolve_existing_path(bshorizon_path)
    dem_paths = {source.key: resolve_existing_path(source.path) for source in dem_sources}

    spots, spot_record = build_spot_heights(read_survey_layer(spot_path), max_pair_distance)
    logger.info(
        "標高点 %d 点を作りました（注記 %d 件・円 %d 件）",
        spot_record["used_pairs"],
        spot_record["notes"],
        spot_record["circles"],
    )
    grids = {key: read_raster_grid(path) for key, path in dem_paths.items()}
    conditions = compare_conditions(grids, spots, read_raster_grid(extent_path))
    logger.info("4 つの条件の比較が終わりました。水平位置のずれを確認します")
    horizontal_shift = check_horizontal_shift(grids, spots)

    summary = {
        "difference_definition": "DEM - 標高点（m。正の値は DEM の方が高い）",
        "primary_condition": PRIMARY_CONDITION,
        "parameters": {
            "survey_crs": SURVEY_CRS,
            "note_level": NOTE_LEVEL,
            "note_type": NOTE_TYPE,
            "circle_level": CIRCLE_LEVEL,
            "circle_type": CIRCLE_TYPE,
            "max_pair_distance_m": max_pair_distance,
            "duplicate_coordinate_decimals": DUPLICATE_COORDINATE_DECIMALS,
        },
        "spot_height_extraction": spot_record,
        "dem_sources": {
            source.key: {
                "path": to_project_relative_string(dem_paths[source.key]),
                "vertical_datum": source.vertical_datum,
            }
            for source in dem_sources
        },
        "vertical_datum_note": (
            "標高点は Hòn Dấu 基準。conditions の差は高さの基準を換算していないため、"
            "平均差・中央値・MAE・RMSE に基準の差を含む。標準偏差と相関は一定の差に左右されない"
        ),
        "conditions": conditions,
        "datum_adjusted_reference": compare_with_datum_offset(
            grids, spots, dem_sources, datum_offset
        ),
        "horizontal_shift_check": horizontal_shift,
        "provenance": build_provenance(
            SCRIPT_NAME, input_paths=[spot_path, *dem_paths.values(), extent_path]
        ),
    }
    save_summary(summary, prepare_output_path(summary_path))
    return summary


def build_result_table(condition: Mapping[str, Any]) -> pd.DataFrame:
    """1 つの条件の結果を、DEM を行とする表にする。

    Args:
        condition: `conditions` の 1 つの要素。

    Returns:
        平均差・中央値・MAE・RMSE・標準偏差・相関の表。
    """
    columns = [
        "mean_difference",
        "median_difference",
        "mae",
        "rmse",
        "std_difference",
        "correlation",
    ]
    return pd.DataFrame(condition["dems"]).T[columns].astype(float)


def main(argv: list[str] | None = None) -> None:
    """コマンドラインから比較を実行する。

    Args:
        argv: コマンドライン引数のリスト。None のときはコマンドラインの引数を使う。
    """
    configure_logging()
    args = parse_arguments(argv)
    summary = run_comparison(
        spot_height_path=args.spot_height_path,
        bshorizon_path=args.bshorizon_path,
        summary_path=args.summary_path,
        max_pair_distance=args.max_pair_distance,
        datum_offset=args.datum_offset,
    )
    for name, condition in summary["conditions"].items():
        print(f"[{name}] {condition['description']}（{condition['point_count']} 点）")
        print(build_result_table(condition).round(3).to_string())
    print(f"結果を保存しました: {args.summary_path.as_posix()}")


if __name__ == "__main__":
    main()
