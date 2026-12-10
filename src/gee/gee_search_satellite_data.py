"""Google Earth Engine を用いた Landsat 8 / Landsat 9 シーン探索・同時出力プログラム。

本スクリプトは、既存の `gee_calc_LST.py` と
`gee_calc_satellite_indices.py` の算出ロジックを維持したまま、
次の2用途を1回の実行で扱えるようにする。

1. 探索専用:
   ROI を完全にカバーするか、LST と衛星指標の有効ピクセル率が
   十分かどうかを一覧化する。
2. エクスポート付き:
   探索結果のうち、ROI 完全包含かつ品質条件を満たすシーンだけを
   Google Drive へ出力する。

対象センサは設定 CSV の `sensors` 列（`;` 区切り、例: `L8;L9`）で指定し、
列がない・空欄の場合は L8 のみとする。センサごとにコレクションを取得して
処理し、結果 CSV の `satellite` 列（`Landsat8` / `Landsat9`）で区別する。処理に失敗したシーンは
センサ別の件数と一覧を最後にログへ要約する。

出力される GeoTIFF は、LST と INDICES を別ファイルで保持する。
これは既存分析フローとの互換性を維持するためである。

出力の格子は、既定では設定 CSV の `output_epsg`（30 m）である。`--native-grid` を
指定すると、Landsat の本来の格子（SR の反射バンドの座標系と `crsTransform`）で出力する。
この場合は再サンプリングによる画素の複製が起きない代わりに、Drive の出力フォルダ名に
`_native_grid` を付けて既定の出力と分け、結果 CSV の既定の出力先へは書かない。
また、条件を満たすシーンでも、観測日時を指定していないものは出力しない。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import ee
import pandas as pd
from tqdm import tqdm

from src.common.config import PROJECT_ROOT, WGS84_EPSG
from src.common.gee import authenticate_gee, load_gee_project_id
from src.common.log_setup import configure_logging
from src.gee.gee_calc_LST import (
    build_drive_export_folder,
    build_export_description,
    calculate_pixel_stats,
    cloud_mask,
    extract_statistics,
    get_matching_toa_image,
    load_config,
    load_roi_from_shapefile,
)
from src.gee.gee_calc_satellite_indices import (
    add_indices,
    build_indices_drive_export_folder,
    calculate_index_stats,
    calculate_valid_pixel_ratio,
    cloud_mask_sr,
    get_target_band_names,
    to_float_or_nan,
)
from src.landsat.landsat_sensor import (
    DEFAULT_SENSOR,
    get_collection_id,
    get_sensor_label,
    parse_sensors,
)
from src.landsat.lst_smw import calculate_lst_smw

DEFAULT_CONFIG_PATH = PROJECT_ROOT / "data" / "input" / "gee_calc_LST_info.csv"
DEFAULT_OUTPUT_CSV = PROJECT_ROOT / "data" / "output" / "gee_search_satellite_data_results.csv"
DEFAULT_RANKING_CSV = PROJECT_ROOT / "data" / "output" / "gee_search_observation_ranking.csv"
ROI_COVERAGE_TOLERANCE = 0.999999

# 既定の出力の画素の大きさ（m）
EXPORT_SCALE_METERS = 30
# 本来の格子を取り出すバンド。LST は TOA の熱赤外（B10）と SR の反射バンドから求めるため、
# SR の格子で出力し、TOA の B10 が同じ格子にあることを出力前に確かめる
NATIVE_GRID_SR_BAND = "SR_B4"
NATIVE_GRID_TOA_BAND = "B10"
# 格子の一致判定で、アフィン変換の係数（m）の差として許す大きさ
NATIVE_GRID_TRANSFORM_TOLERANCE = 1e-6
NATIVE_GRID_DRIVE_FOLDER_SUFFIX = "_native_grid"
NATIVE_GRID_COLUMNS = ("native_grid_crs", "native_grid_transform")


logger = logging.getLogger(__name__)


class GridMismatchError(ValueError):
    """SR と TOA の格子が一致しないことを表す例外。

    シーンごとの失敗として記録して処理を続けると、出力されなかったことに気付きにくい。
    そのため、シーン単位の例外処理では捕まえず、実行全体を止める。
    """


@dataclass(frozen=True)
class NativeGrid:
    """Landsat の本来の格子（座標系とアフィン変換の係数）。

    Attributes:
        crs: 座標系の識別子（例: `EPSG:32648`）。
        transform: `crsTransform` に渡すアフィン変換の係数 6 個
            （x 方向の画素の大きさ, 回転, 原点の x, 回転, y 方向の画素の大きさ, 原点の y）。
    """

    crs: str
    transform: tuple[float, ...]

    def to_record(self) -> dict[str, Any]:
        """JSON に記録する形の辞書を返す。

        Returns:
            dict[str, Any]: `crs` と `transform`（リスト）を持つ辞書。
        """
        return {"crs": self.crs, "transform": list(self.transform)}


def parse_arguments() -> argparse.Namespace:
    """コマンドライン引数を解析する。

    Returns:
        argparse.Namespace: 解析済み引数。
    """
    parser = argparse.ArgumentParser(
        description=(
            "Landsat 8 / Landsat 9 シーンの探索を行い、必要時に LST と衛星指標を同時出力する。"
        )
    )
    parser.add_argument(
        "--config-path",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="設定CSVのパス。",
    )
    parser.add_argument(
        "--output-csv-path",
        type=Path,
        default=DEFAULT_OUTPUT_CSV,
        help="探索結果CSVの出力先。",
    )
    parser.add_argument(
        "--export",
        action="store_true",
        help="条件を満たすシーンを Google Drive へ出力する。",
    )
    parser.add_argument(
        "--target-observation-datetimes",
        nargs="*",
        default=None,
        help=(
            "指定した観測日時だけをエクスポート対象にする。"
            "例: 2024-11-30T03:23:36 2023-07-23T03:23:09"
        ),
    )
    parser.add_argument(
        "--rerank-only",
        action="store_true",
        help=(
            "GEE へ接続せず、既存の探索結果CSVから実効ROIカバー率を算出し、"
            "結果CSVへの列追加とランキングCSVの出力のみを行う。"
        ),
    )
    parser.add_argument(
        "--ranking-csv-path",
        type=Path,
        default=DEFAULT_RANKING_CSV,
        help="--rerank-only 時のランキングCSV出力先。",
    )
    parser.add_argument(
        "--native-grid",
        action="store_true",
        help=(
            "Landsat の本来の格子（SR の反射バンドの座標系と crsTransform）で出力する。"
            "--export と --target-observation-datetimes（観測日時は1つだけ）が必要で、"
            "--output-csv-path には既定と異なるパスを指定する。"
            "出力するのは指定した観測日時のシーンだけである。"
        ),
    )
    args = parser.parse_args()
    error_message = find_native_grid_argument_error(args)
    if error_message:
        parser.error(error_message)
    return args


def find_native_grid_argument_error(args: argparse.Namespace) -> str:
    """`--native-grid` と他の引数の組み合わせの誤りを探す。

    本来の格子での出力は、指定した観測1つだけを既定と別の出力先へ出す用途に限る。
    既定の結果 CSV を上書きしたり、条件を満たす全シーンを出力したりしないよう、
    引数の組み合わせを制限する。

    Args:
        args: 解析済みの引数。

    Returns:
        str: 誤りの説明。誤りがなければ空文字。
    """
    if not args.native_grid:
        return ""
    if args.rerank_only:
        return "--native-grid は --rerank-only と同時に指定できません。"
    if not args.export:
        return "--native-grid には --export が必要です。"
    # 空白だけの指定は main() で取り除かれ、指定なしと同じになるため、ここで弾く
    targets = {text.strip() for text in args.target_observation_datetimes or [] if text.strip()}
    if not targets:
        return "--native-grid には --target-observation-datetimes で観測日時の指定が必要です。"
    # 格子の確認はシーンごとに出力の直前で行う。観測を複数にすると、後の観測で格子が
    # 一致せずに止まったとき、先の観測のタスクだけが起動して結果 CSV に記録されないため、1つに限る
    if len(targets) > 1:
        return (
            "--native-grid では --target-observation-datetimes に観測日時を1つだけ"
            "指定してください。"
        )
    if Path(args.output_csv_path).resolve() == DEFAULT_OUTPUT_CSV.resolve():
        return "--native-grid では --output-csv-path に既定と異なるパスを指定してください。"
    return ""


def get_raw_landsat_collections(
    start_date: str,
    end_date: str,
    roi: ee.Geometry,
    sensor: str = DEFAULT_SENSOR,
) -> tuple[ee.ImageCollection, ee.ImageCollection]:
    """未マスクの Landsat TOA/SR コレクションを指定センサについて取得する。

    Args:
        start_date (str): 開始日。
        end_date (str): 終了日。
        roi (ee.Geometry): 対象 ROI。
        sensor (str): センサ名（"L8" / "L9"）。

    Returns:
        tuple[ee.ImageCollection, ee.ImageCollection]:
            TOA コレクションと未マスク SR コレクション。

    Raises:
        ValueError: 未定義のセンサ名の場合。
    """
    collection_toa = (
        ee.ImageCollection(get_collection_id(sensor, "toa"))
        .filterDate(start_date, end_date)
        .filterBounds(roi)
    )
    collection_sr_raw = (
        ee.ImageCollection(get_collection_id(sensor, "sr"))
        .filterDate(start_date, end_date)
        .filterBounds(roi)
    )
    return collection_toa, collection_sr_raw


def build_target_date_ranges(target_observation_datetimes: set[str]) -> list[tuple[str, str]]:
    """観測日時集合から、対象日ごとの日付範囲（開始日, 翌日）を作る。

    同じ日付の観測日時は1つの範囲にまとめ、開始日の昇順に並べる。
    終了日は GEE の `filterDate` と同じく範囲に含まない（翌日の0時）。

    Args:
        target_observation_datetimes (set[str]): 対象観測日時集合
            （`YYYY-MM-DDTHH:MM:SS` 形式。先頭10文字を日付として用いる）。

    Returns:
        list[tuple[str, str]]: `(開始日, 翌日)` の ISO 形式日付の組のリスト。
    """
    target_dates = sorted(
        {observation_datetime[:10] for observation_datetime in target_observation_datetimes}
    )
    return [
        (date_text, (dt.date.fromisoformat(date_text) + dt.timedelta(days=1)).isoformat())
        for date_text in target_dates
    ]


def filter_collection_by_target_dates(
    collection: ee.ImageCollection,
    target_observation_datetimes: set[str] | None,
) -> ee.ImageCollection:
    """指定観測日時の日付だけに ImageCollection を絞り込む。

    対象日ごとの日付範囲を `ee.Filter.Or` でまとめ、元のコレクションに1回だけ
    `filter` をかける。日付ごとに絞り込んだコレクションを `merge` すると、
    GEE が `system:index` に結合元の番号（`1_`・`2_`、3日以上では `1_1_` のような
    入れ子）を付け、結果CSVの `scene_index` が通常の探索結果と一致しなくなるため。

    Args:
        collection (ee.ImageCollection): 絞り込み対象コレクション。
        target_observation_datetimes (set[str] | None): 対象観測日時集合。

    Returns:
        ee.ImageCollection: 対象日付の画像だけを含むコレクション
            （`system:index` は元のコレクションのまま）。
    """
    if not target_observation_datetimes:
        return collection

    date_filters = [
        ee.Filter.date(start_date, end_date)
        for start_date, end_date in build_target_date_ranges(target_observation_datetimes)
    ]
    return collection.filter(ee.Filter.Or(*date_filters))


def calculate_scene_coverage_ratio(image: ee.Image, roi: ee.Geometry) -> float:
    """雲マスク前のシーン footprint が ROI をどこまで覆うかを計算する。

    Args:
        image (ee.Image): 未マスクの Landsat 画像。
        roi (ee.Geometry): 判定対象の ROI。

    Returns:
        float: ROI に対する footprint の被覆率。
    """
    roi_area = ee.Number(roi.area(1))
    intersection_area = ee.Number(roi.intersection(image.geometry(), ee.ErrorMargin(1)).area(1))
    roi_area_value = float(roi_area.getInfo() or 0.0)
    intersection_area_value = float(intersection_area.getInfo() or 0.0)
    if roi_area_value == 0:
        return 0.0
    return intersection_area_value / roi_area_value


def scene_covers_roi(image: ee.Image, roi: ee.Geometry) -> tuple[bool, float]:
    """シーン footprint が ROI を完全包含するか判定する。

    Args:
        image (ee.Image): 未マスクの Landsat 画像。
        roi (ee.Geometry): 判定対象の ROI。

    Returns:
        tuple[bool, float]: 完全包含フラグと被覆率。
    """
    coverage_ratio = calculate_scene_coverage_ratio(image, roi)
    return coverage_ratio >= ROI_COVERAGE_TOLERANCE, coverage_ratio


def build_lst_image(
    raw_sr_image: ee.Image,
    collection_toa: ee.ImageCollection,
    roi: ee.Geometry,
    sensor: str = DEFAULT_SENSOR,
    use_ndvi: bool = True,
) -> ee.Image:
    """既存 LST ロジックと同一条件で LST 画像を作成する。

    Args:
        raw_sr_image (ee.Image): 未マスクの SR 画像。
        collection_toa (ee.ImageCollection): TOA コレクション（SR と同じセンサ）。
        roi (ee.Geometry): ROI。
        sensor (str): 画像の取得元センサ名（"L8" / "L9"）。SMW 係数の選択に用いる。
        use_ndvi (bool): 放射率を同じシーンの NDVI から求めるか。既定の True が
            分析に用いる LST の算出条件であり、False は ASTER GEDv3 の静的な放射率
            （EM0）を用いる（放射率の感度分析の対照用）。False の場合も、全バンドを
            雲マスク後の SR から求めた NDVI の有効画素に限る。

    Returns:
        ee.Image: LST バンド付き画像（放射率は `EM` バンド）。
    """
    lst_sr_image = cloud_mask(raw_sr_image)
    toa_image = get_matching_toa_image(lst_sr_image, collection_toa)
    lst_image = calculate_lst_smw(lst_sr_image, toa_image, roi, use_ndvi=use_ndvi, sensor=sensor)
    if use_ndvi:
        return lst_image
    # 雲マスクは SR にしか掛からず、NDVI 由来の放射率はそれを引き継ぐが、EM0 は ASTER から
    # 直接取るため引き継がない。TOA の B10 も未マスクのため、そのままでは雲の画素にも LST が
    # 入る。NDVI 版と同じ有効画素で比べられるよう、SR 由来の NDVI のマスクを掛ける
    return lst_image.updateMask(lst_image.select("NDVI").mask())


def build_indices_image(raw_sr_image: ee.Image) -> ee.Image:
    """既存指標ロジックと同一条件で NDVI/NDBI/NDWI 画像を作成する。

    Args:
        raw_sr_image (ee.Image): 未マスクの SR 画像。

    Returns:
        ee.Image: 指標バンド付き画像。
    """
    return add_indices(cloud_mask_sr(raw_sr_image))


def build_lst_result(image: ee.Image, roi: ee.Geometry) -> dict[str, float]:
    """LST 側の統計量と有効ピクセル率をまとめる。

    Args:
        image (ee.Image): LST 画像。
        roi (ee.Geometry): 集計対象 ROI。

    Returns:
        dict[str, float]: LST 関連の結果辞書。
    """
    pixel_stats = calculate_pixel_stats(image, roi)
    total_pixels = float(pixel_stats.get("total_pixels") or 0.0)
    valid_pixels = float(pixel_stats.get("valid_pixels") or 0.0)
    valid_ratio = (valid_pixels / total_pixels * 100.0) if total_pixels > 0 else 0.0
    temperature_stats = extract_statistics(image, roi)

    return {
        "lst_total_pixels": total_pixels,
        "lst_valid_pixels": valid_pixels,
        "lst_valid_pixel_ratio": valid_ratio,
        "lst_mean_temp_c": to_float_or_nan(temperature_stats.get("mean")),
        "lst_min_temp_c": to_float_or_nan(temperature_stats.get("min")),
        "lst_max_temp_c": to_float_or_nan(temperature_stats.get("max")),
        "lst_std_temp_c": to_float_or_nan(temperature_stats.get("std")),
    }


def build_indices_result(
    image: ee.Image, roi: ee.Geometry, band_names: list[str]
) -> dict[str, float]:
    """衛星指標側の統計量と有効ピクセル率をまとめる。

    Args:
        image (ee.Image): 指標画像。
        roi (ee.Geometry): 集計対象 ROI。
        band_names (list[str]): 指標バンド名一覧。

    Returns:
        dict[str, float]: 指標関連の結果辞書。
    """
    valid_ratio = calculate_valid_pixel_ratio(image, roi, band_name="NDVI")
    index_stats = calculate_index_stats(image, roi, band_names)

    return {
        "indices_valid_pixel_ratio": valid_ratio,
        **index_stats,
    }


def calculate_effective_roi_coverage(
    scene_coverage_ratio: float | None, valid_pixel_ratio: float | None
) -> float:
    """シーンのROI被覆率と有効ピクセル率から、実効ROIカバー率を算出する。

    `scene_coverage_ratio` は 0-1 スケール、`valid_pixel_ratio` は 0-100 スケール
    （`lst_valid_pixel_ratio` / `indices_valid_pixel_ratio` と同一）で受け取り、
    戻り値は `*_valid_pixel_ratio` に合わせて 0-100 スケールに統一する。

    Args:
        scene_coverage_ratio (float | None): ROIに対するシーンfootprintの被覆率（0-1）。
        valid_pixel_ratio (float | None): ROI内の有効ピクセル率（0-100）。

    Returns:
        float: 実効ROIカバー率（0-100）。入力が欠損（None/NaN）の場合はNaN。
    """
    if scene_coverage_ratio is None or valid_pixel_ratio is None:
        return float("nan")
    if math.isnan(scene_coverage_ratio) or math.isnan(valid_pixel_ratio):
        return float("nan")
    return float(scene_coverage_ratio) * float(valid_pixel_ratio)


def build_effective_roi_coverage_result(
    scene_coverage_ratio: float | None,
    lst_valid_pixel_ratio: float | None,
    indices_valid_pixel_ratio: float | None,
) -> dict[str, float]:
    """LST・指標それぞれの実効ROIカバー率と、選定キーとなる最小値をまとめる。

    最小値を選定キーとするのは、`build_dataset.validate_observation_consistency()`
    がLSTと衛星指標を同一観測に強制するため、分析に使えるのは両方が有効な
    セルに限られるからである。平均を取ると片方の欠測が薄まり、実際に使える
    セル数を過大評価する。

    Args:
        scene_coverage_ratio (float | None): ROIに対するシーンfootprintの被覆率（0-1）。
        lst_valid_pixel_ratio (float | None): LSTの有効ピクセル率（0-100）。
        indices_valid_pixel_ratio (float | None): 衛星指標の有効ピクセル率（0-100）。

    Returns:
        dict[str, float]: `lst_effective_roi_coverage` / `indices_effective_roi_coverage` /
            `effective_roi_coverage`（前2列の最小値）を含む辞書。
    """
    lst_effective_roi_coverage = calculate_effective_roi_coverage(
        scene_coverage_ratio, lst_valid_pixel_ratio
    )
    indices_effective_roi_coverage = calculate_effective_roi_coverage(
        scene_coverage_ratio, indices_valid_pixel_ratio
    )
    if math.isnan(lst_effective_roi_coverage) or math.isnan(indices_effective_roi_coverage):
        effective_roi_coverage = float("nan")
    else:
        effective_roi_coverage = min(lst_effective_roi_coverage, indices_effective_roi_coverage)

    return {
        "lst_effective_roi_coverage": lst_effective_roi_coverage,
        "indices_effective_roi_coverage": indices_effective_roi_coverage,
        "effective_roi_coverage": effective_roi_coverage,
    }


def determine_export_reason(
    scene_covers_roi_flag: bool,
    lst_valid_ratio: float,
    indices_valid_ratio: float,
    valid_threshold: float,
) -> str:
    """エクスポート可否の理由を簡潔に返す。

    Args:
        scene_covers_roi_flag (bool): ROI 完全包含フラグ。
        lst_valid_ratio (float): LST 有効ピクセル率。
        indices_valid_ratio (float): 指標有効ピクセル率。
        valid_threshold (float): 閾値。

    Returns:
        str: 判定理由。
    """
    reasons: list[str] = []

    if not scene_covers_roi_flag:
        reasons.append("scene_does_not_cover_roi")
    if lst_valid_ratio < valid_threshold:
        reasons.append("lst_valid_ratio_below_threshold")
    if indices_valid_ratio < valid_threshold:
        reasons.append("indices_valid_ratio_below_threshold")

    if not reasons:
        return "eligible"
    return "|".join(reasons)


def parse_projection_info(projection_info: dict[str, Any]) -> NativeGrid:
    """GEE の `Projection.getInfo()` の結果から格子を取り出す。

    Args:
        projection_info: `projection().getInfo()` の辞書（`crs` と `transform` を持つ）。

    Returns:
        NativeGrid: 座標系とアフィン変換の係数。

    Raises:
        ValueError: `crs` が識別子の文字列で得られない場合（WKT だけで表された投影など）、
            または `transform` が数値 6 個でない場合。
    """
    crs = projection_info.get("crs")
    if not isinstance(crs, str) or not crs:
        raise ValueError(f"投影の座標系を識別子で取り出せません: {projection_info}")
    transform = projection_info.get("transform")
    if (
        not isinstance(transform, list | tuple)
        or len(transform) != 6
        or not all(isinstance(value, int | float) for value in transform)
    ):
        raise ValueError(f"投影のアフィン変換の係数が数値 6 個ではありません: {projection_info}")
    return NativeGrid(crs=crs, transform=tuple(float(value) for value in transform))


def fetch_band_grid(image: ee.Image, band_name: str) -> NativeGrid:
    """画像の指定バンドの格子を GEE から取得する。

    Args:
        image: 画像。
        band_name: 格子を取り出すバンド名。

    Returns:
        NativeGrid: そのバンドの座標系とアフィン変換の係数。
    """
    return parse_projection_info(image.select(band_name).projection().getInfo())


def validate_same_grid(sr_grid: NativeGrid, toa_grid: NativeGrid) -> None:
    """SR と TOA の格子が同じであることを確かめる。

    LST は TOA の熱赤外と SR の反射バンド（NDVI 由来の放射率）から求める。両者の格子が
    ずれていると、SR の格子で出力したときに熱赤外の側だけが再サンプリングされるため、
    出力の前に止める。

    Args:
        sr_grid: SR の反射バンドの格子。
        toa_grid: TOA の熱赤外バンドの格子。

    Raises:
        GridMismatchError: 座標系、またはアフィン変換の係数が一致しない場合。
    """
    same_transform = len(sr_grid.transform) == len(toa_grid.transform) and all(
        math.isclose(sr_value, toa_value, rel_tol=0.0, abs_tol=NATIVE_GRID_TRANSFORM_TOLERANCE)
        for sr_value, toa_value in zip(sr_grid.transform, toa_grid.transform, strict=True)
    )
    if sr_grid.crs != toa_grid.crs or not same_transform:
        raise GridMismatchError(
            "SR と TOA の格子が一致しないため、本来の格子で出力できません: "
            f"SR={sr_grid.to_record()}, TOA={toa_grid.to_record()}"
        )


def resolve_native_grid(raw_sr_image: ee.Image, collection_toa: ee.ImageCollection) -> NativeGrid:
    """シーンの本来の格子を取得し、SR と TOA で一致することを確かめる。

    Args:
        raw_sr_image: 未マスクの SR 画像。
        collection_toa: TOA コレクション（SR と同じセンサ）。

    Returns:
        NativeGrid: SR の反射バンドの格子。

    Raises:
        GridMismatchError: SR と TOA の格子が一致しない場合。
    """
    sr_grid = fetch_band_grid(raw_sr_image, NATIVE_GRID_SR_BAND)
    toa_image = get_matching_toa_image(raw_sr_image, collection_toa)
    toa_grid = fetch_band_grid(toa_image, NATIVE_GRID_TOA_BAND)
    validate_same_grid(sr_grid, toa_grid)
    return sr_grid


def build_native_grid_drive_folder(folder_name: str) -> str:
    """本来の格子で出力するときの Drive のフォルダ名を作る。

    既定の出力と同じファイル名になるため、フォルダ名で区別する。

    Args:
        folder_name: 既定の出力の Drive フォルダ名。

    Returns:
        str: 接尾辞 `_native_grid` を付けたフォルダ名。
    """
    return f"{folder_name}{NATIVE_GRID_DRIVE_FOLDER_SUFFIX}"


def build_export_grid_parameters(
    output_epsg: int, native_grid: NativeGrid | None
) -> dict[str, Any]:
    """`Export.image.toDrive` に渡す格子の引数を作る。

    Args:
        output_epsg: 既定の出力 EPSG。`native_grid` を指定した場合は使わない。
        native_grid: 本来の格子。None の場合は既定（`output_epsg`・30 m）にする。

    Returns:
        dict[str, Any]: 既定では `crs` と `scale`、本来の格子では `crs` と `crsTransform`
            （GEE は `scale` と `crsTransform` の同時指定を受け付けない）。
    """
    if native_grid is None:
        return {"crs": f"EPSG:{output_epsg}", "scale": EXPORT_SCALE_METERS}
    return {"crs": native_grid.crs, "crsTransform": list(native_grid.transform)}


def export_lst_to_drive(
    image: ee.Image,
    roi: ee.Geometry,
    output_epsg: int,
    folder_name: str,
    description: str,
    observation_datetime_utc: str,
    native_grid: NativeGrid | None = None,
) -> None:
    """LST 画像を ROI クリップ済み GeoTIFF として Drive に出力する。

    Args:
        image (ee.Image): LST 画像。
        roi (ee.Geometry): ROI。
        output_epsg (int): 出力 EPSG（`native_grid` を指定した場合は使わない）。
        folder_name (str): Drive フォルダ名。
        description (str): ファイル接頭辞。
        observation_datetime_utc (str): 観測日時。
        native_grid (NativeGrid | None): 本来の格子。指定した場合はこの格子で出力する。
    """
    export_image = (
        image.clip(roi).select("LST").set({"observation_datetime_utc": observation_datetime_utc})
    )

    task = ee.batch.Export.image.toDrive(
        image=export_image,
        description=description,
        folder=folder_name,
        fileNamePrefix=description,
        region=roi,
        maxPixels=1e13,
        fileFormat="GeoTIFF",
        **build_export_grid_parameters(output_epsg, native_grid),
    )
    task.start()


def export_indices_to_drive(
    image: ee.Image,
    roi: ee.Geometry,
    output_epsg: int,
    folder_name: str,
    description: str,
    observation_datetime_utc: str,
    band_names: list[str],
    native_grid: NativeGrid | None = None,
) -> None:
    """指標画像を ROI クリップ済み GeoTIFF として Drive に出力する。

    Args:
        image (ee.Image): 指標画像。
        roi (ee.Geometry): ROI。
        output_epsg (int): 出力 EPSG（`native_grid` を指定した場合は使わない）。
        folder_name (str): Drive フォルダ名。
        description (str): ファイル接頭辞。
        observation_datetime_utc (str): 観測日時。
        band_names (list[str]): 出力バンド名。
        native_grid (NativeGrid | None): 本来の格子。指定した場合はこの格子で出力する。
    """
    export_image = (
        image.clip(roi)
        .select(band_names)
        .set({"observation_datetime_utc": observation_datetime_utc})
    )

    task = ee.batch.Export.image.toDrive(
        image=export_image,
        description=description,
        folder=folder_name,
        fileNamePrefix=description,
        region=roi,
        maxPixels=1e13,
        fileFormat="GeoTIFF",
        **build_export_grid_parameters(output_epsg, native_grid),
    )
    task.start()


def count_scenes_by_path_row(scene_rows: list[list[Any]]) -> dict[str, int]:
    """WRS-2 の path/row ごとのシーン件数を数える。

    Args:
        scene_rows (list[list[Any]]): 各シーンの `[WRS_PATH, WRS_ROW, ...]`
            （GEE から取得した値。先頭2要素のみを用いる）。

    Returns:
        dict[str, int]: `"PPP/RRR"`（3桁ゼロ埋め）をキー、件数を値とする辞書（キーの昇順）。
    """
    counts = Counter(f"{int(row[0]):03d}/{int(row[1]):03d}" for row in scene_rows)
    return dict(sorted(counts.items()))


def build_failure_summary_lines(
    image_counts: dict[str, int], failures: list[dict[str, Any]]
) -> list[str]:
    """処理に失敗したシーンのセンサ別要約をログ出力用の行として組み立てる。

    Args:
        image_counts (dict[str, int]): センサ名 -> 処理対象のシーン数。
        failures (list[dict[str, Any]]): 失敗シーンの記録。各要素は
            `sensor`・`index`・`scene_index`・`error` を持つ。

    Returns:
        list[str]: センサごとの「対象・成功・失敗」件数の行と、失敗シーン1件ごとの行。

    Raises:
        ValueError: `image_counts` にないセンサの失敗記録を含む場合（件数を算出できないため）。
    """
    failures_by_sensor: dict[str, list[dict[str, Any]]] = {sensor: [] for sensor in image_counts}
    for failure in failures:
        if failure["sensor"] not in failures_by_sensor:
            raise ValueError(f"処理対象のシーン数が不明なセンサの失敗記録です: {failure['sensor']}")
        failures_by_sensor[failure["sensor"]].append(failure)

    lines: list[str] = []
    for sensor, sensor_failures in failures_by_sensor.items():
        image_count = image_counts[sensor]
        lines.append(
            f"{get_sensor_label(sensor)}: 対象 {image_count} 件 / "
            f"成功 {image_count - len(sensor_failures)} 件 / 失敗 {len(sensor_failures)} 件"
        )
        for failure in sensor_failures:
            lines.append(
                f"  失敗: index={failure['index']}, scene_index={failure['scene_index']}, "
                f"error={failure['error']}"
            )
    return lines


def build_scene_drive_folders(
    config: dict[str, Any], date_text: str, native_grid: bool
) -> tuple[str, str]:
    """1シーンの LST・指標の Drive の出力フォルダ名を作る。

    Args:
        config: 設定辞書。
        date_text: 観測日（`YYYY-MM-DD`）。
        native_grid: 本来の格子で出力するか（する場合は既定のフォルダと分ける）。

    Returns:
        tuple[str, str]: LST と指標の Drive フォルダ名。
    """
    lst_drive_folder = build_drive_export_folder(config, date_text)
    indices_drive_folder = build_indices_drive_export_folder(config, date_text)
    if not native_grid:
        return lst_drive_folder, indices_drive_folder
    return (
        build_native_grid_drive_folder(lst_drive_folder),
        build_native_grid_drive_folder(indices_drive_folder),
    )


def build_empty_export_record(native_grid: bool) -> dict[str, str]:
    """出力しなかったシーンの、結果 CSV の出力先の列を作る。

    Args:
        native_grid: 本来の格子で出力する実行か（する場合は格子の列も空で加える）。

    Returns:
        dict[str, str]: 出力先・出力名（と格子）の列を空文字にした辞書。
    """
    record = {
        "lst_drive_folder": "",
        "indices_drive_folder": "",
        "lst_export_description": "",
        "indices_export_description": "",
    }
    if native_grid:
        record.update(dict.fromkeys(NATIVE_GRID_COLUMNS, ""))
    return record


def start_scene_exports(
    lst_image: ee.Image,
    indices_image: ee.Image,
    raw_sr_image: ee.Image,
    collection_toa: ee.ImageCollection,
    roi: ee.Geometry,
    config: dict[str, Any],
    band_names: list[str],
    observation_datetime_utc: str,
    sensor: str,
    native_grid: bool,
) -> dict[str, str]:
    """1シーンの LST・指標の出力タスクを起動し、結果 CSV に記録する列を返す。

    本来の格子で出力する場合は、どちらのタスクも起動する前に格子を取得して
    SR と TOA の一致を確かめる（片方だけ出力された状態を残さないため）。

    Args:
        lst_image: LST 画像。
        indices_image: 指標画像。
        raw_sr_image: 未マスクの SR 画像（本来の格子の取得に用いる）。
        collection_toa: TOA コレクション（SR と同じセンサ）。
        roi: ROI。
        config: 設定辞書。
        band_names: 指標バンド名一覧。
        observation_datetime_utc: 観測日時。
        sensor: センサ名（"L8" / "L9"）。
        native_grid: 本来の格子で出力するか。

    Returns:
        dict[str, str]: 出力先・出力名の列（本来の格子では格子の列も含む）。

    Raises:
        GridMismatchError: 本来の格子で、SR と TOA の格子が一致しない場合。
    """
    output_epsg = int(config.get("output_epsg", WGS84_EPSG))
    lst_drive_folder, indices_drive_folder = build_scene_drive_folders(
        config, observation_datetime_utc[:10], native_grid
    )
    grid = resolve_native_grid(raw_sr_image, collection_toa) if native_grid else None
    lst_export_description = build_export_description("LST", observation_datetime_utc, sensor)
    indices_export_description = build_export_description(
        "INDICES", observation_datetime_utc, sensor
    )
    export_lst_to_drive(
        image=lst_image,
        roi=roi,
        output_epsg=output_epsg,
        folder_name=lst_drive_folder,
        description=lst_export_description,
        observation_datetime_utc=observation_datetime_utc,
        native_grid=grid,
    )
    export_indices_to_drive(
        image=indices_image,
        roi=roi,
        output_epsg=output_epsg,
        folder_name=indices_drive_folder,
        description=indices_export_description,
        observation_datetime_utc=observation_datetime_utc,
        band_names=band_names,
        native_grid=grid,
    )
    record = {
        "lst_drive_folder": lst_drive_folder,
        "indices_drive_folder": indices_drive_folder,
        "lst_export_description": lst_export_description,
        "indices_export_description": indices_export_description,
    }
    if grid is not None:
        record["native_grid_crs"] = grid.crs
        record["native_grid_transform"] = json.dumps(list(grid.transform))
    return record


def should_start_export(
    export_enabled: bool,
    export_eligible: bool,
    forced_export: bool,
    native_grid: bool,
) -> bool:
    """1シーンの出力タスクを起動するかを決める。

    既定では、条件を満たすシーンと観測日時を指定したシーンを出力する。
    本来の格子のときは、指定した観測日時のシーンだけを出力する。
    探索は観測日単位で絞り込むため、同じ日の別シーンが条件を満たすと、
    指定していない観測まで本来の格子で出力されてしまうのを防ぐ。

    Args:
        export_enabled (bool): エクスポート実行フラグ。
        export_eligible (bool): シーンが出力の条件を満たすか。
        forced_export (bool): シーンの観測日時が指定されているか。
        native_grid (bool): Landsat の本来の格子で出力するか。

    Returns:
        bool: 出力タスクを起動するなら True。
    """
    if not export_enabled:
        return False
    if native_grid:
        return forced_export
    return export_eligible or forced_export


def process_scene(
    raw_sr_image: ee.Image,
    collection_toa: ee.ImageCollection,
    roi: ee.Geometry,
    config: dict[str, Any],
    band_names: list[str],
    export_enabled: bool,
    target_observation_datetimes: set[str] | None = None,
    sensor: str = DEFAULT_SENSOR,
    native_grid: bool = False,
) -> dict[str, Any]:
    """1シーン分の探索結果を作成し、必要時は同時エクスポートする。

    Args:
        raw_sr_image (ee.Image): 未マスク SR 画像。
        collection_toa (ee.ImageCollection): TOA コレクション（SR と同じセンサ）。
        roi (ee.Geometry): ROI。
        config (dict[str, Any]): 設定辞書。
        band_names (list[str]): 指標バンド名一覧。
        export_enabled (bool): エクスポート実行フラグ。
        target_observation_datetimes (set[str] | None):
            強制エクスポート対象の観測日時集合。
        sensor (str): 画像の取得元センサ名（"L8" / "L9"）。SMW 係数・出力名・
            結果の `satellite` 列に用いる。
        native_grid (bool): Landsat の本来の格子で出力するか。

    Returns:
        dict[str, Any]: 探索結果。
    """
    observation_datetime_utc = (
        ee.Date(raw_sr_image.get("system:time_start")).format("YYYY-MM-dd'T'HH:mm:ss").getInfo()
    )
    date_text = observation_datetime_utc[:10]
    scene_index = ee.String(raw_sr_image.get("system:index")).getInfo()
    cloud_cover_info = raw_sr_image.get("CLOUD_COVER").getInfo()
    cloud_cover = to_float_or_nan(cloud_cover_info)

    scene_covers_roi_flag, scene_coverage_ratio = scene_covers_roi(raw_sr_image, roi)
    lst_image = build_lst_image(raw_sr_image, collection_toa, roi, sensor=sensor)
    indices_image = build_indices_image(raw_sr_image)

    lst_result = build_lst_result(lst_image, roi)
    indices_result = build_indices_result(indices_image, roi, band_names)
    valid_threshold = float(config.get("valid_pixel_threshold", 50))
    export_reason = determine_export_reason(
        scene_covers_roi_flag=scene_covers_roi_flag,
        lst_valid_ratio=lst_result["lst_valid_pixel_ratio"],
        indices_valid_ratio=indices_result["indices_valid_pixel_ratio"],
        valid_threshold=valid_threshold,
    )
    export_eligible = export_reason == "eligible"
    forced_export = (
        target_observation_datetimes is not None
        and observation_datetime_utc in target_observation_datetimes
    )

    export_record = build_empty_export_record(native_grid)
    exported = False
    if should_start_export(export_enabled, export_eligible, forced_export, native_grid):
        export_record = start_scene_exports(
            lst_image=lst_image,
            indices_image=indices_image,
            raw_sr_image=raw_sr_image,
            collection_toa=collection_toa,
            roi=roi,
            config=config,
            band_names=band_names,
            observation_datetime_utc=observation_datetime_utc,
            sensor=sensor,
            native_grid=native_grid,
        )
        exported = True

    result = {
        "date": date_text,
        "observation_datetime_utc": observation_datetime_utc,
        "scene_index": scene_index,
        "satellite": get_sensor_label(sensor),
        "cloud_cover": cloud_cover,
        "scene_covers_roi": scene_covers_roi_flag,
        "scene_coverage_ratio": scene_coverage_ratio,
        "export_requested": export_enabled,
        "export_eligible": export_eligible,
        "forced_export": forced_export,
        "export_reason": export_reason,
        "exported": exported,
        **export_record,
    }
    result.update(lst_result)
    result.update(indices_result)
    result.update(
        build_effective_roi_coverage_result(
            scene_coverage_ratio=scene_coverage_ratio,
            lst_valid_pixel_ratio=lst_result["lst_valid_pixel_ratio"],
            indices_valid_pixel_ratio=indices_result["indices_valid_pixel_ratio"],
        )
    )
    return result


def process_sensor_scenes(
    sensor: str,
    roi: ee.Geometry,
    config: dict[str, Any],
    band_names: list[str],
    export_enabled: bool,
    target_observation_datetimes: set[str] | None = None,
    native_grid: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """1センサ分のコレクションを取得し、各シーンを探索する。

    Args:
        sensor (str): センサ名（"L8" / "L9"）。
        roi (ee.Geometry): ROI。
        config (dict[str, Any]): 設定辞書（start_date / end_date を含む）。
        band_names (list[str]): 指標バンド名一覧。
        export_enabled (bool): エクスポート実行フラグ。
        target_observation_datetimes (set[str] | None):
            強制エクスポート対象の観測日時集合（指定時は対象日付のシーンに絞り込む）。
        native_grid (bool): Landsat の本来の格子で出力するか。

    Returns:
        tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
            (探索結果のリスト, 失敗シーンの記録のリスト, 処理対象のシーン数)。

    Raises:
        GridMismatchError: 本来の格子で、SR と TOA の格子が一致しないシーンがある場合。
    """
    sensor_label = get_sensor_label(sensor)
    collection_toa, collection_sr_raw = get_raw_landsat_collections(
        config["start_date"], config["end_date"], roi, sensor=sensor
    )
    collection_toa = filter_collection_by_target_dates(collection_toa, target_observation_datetimes)
    collection_sr_raw = filter_collection_by_target_dates(
        collection_sr_raw, target_observation_datetimes
    )
    image_count = int(collection_sr_raw.size().getInfo())
    if image_count == 0:
        logger.warning("対象画像が0件です（%s）。", sensor_label)
        return [], [], 0

    # path/row と system:index を toList と同じ順序で1回の往復でまとめて取得する。
    # path/row 別件数は CSV 件数との差（失敗件数）の追跡に、system:index は失敗シーンの特定に用いる
    scene_rows = ee.List(
        collection_sr_raw.reduceColumns(
            ee.Reducer.toList(3), ["WRS_PATH", "WRS_ROW", "system:index"]
        ).get("list")
    ).getInfo()
    logger.info("%s の探索対象シーン数: %s", sensor_label, image_count)
    for path_row, count in count_scenes_by_path_row(scene_rows).items():
        logger.info("  %s path/row=%s: %s 件", sensor_label, path_row, count)

    scene_indices = [row[2] for row in scene_rows]
    image_list = collection_sr_raw.toList(image_count)
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    for index in tqdm(range(image_count), desc=f"シーン探索中（{sensor_label}）"):
        raw_sr_image = ee.Image(image_list.get(index))
        try:
            result = process_scene(
                raw_sr_image=raw_sr_image,
                collection_toa=collection_toa,
                roi=roi,
                config=config,
                band_names=band_names,
                export_enabled=export_enabled,
                target_observation_datetimes=target_observation_datetimes,
                sensor=sensor,
                native_grid=native_grid,
            )
            results.append(result)
            logger.info(
                "%s %s processed: coverage=%.6f, lst_valid=%.2f, indices_valid=%.2f, "
                "eligible=%s, forced=%s",
                sensor_label,
                result["observation_datetime_utc"],
                result["scene_coverage_ratio"],
                result["lst_valid_pixel_ratio"],
                result["indices_valid_pixel_ratio"],
                result["export_eligible"],
                result["forced_export"],
            )
        except GridMismatchError:
            # 失敗として記録して続けると出力されなかったことに気付きにくいため、全体を止める
            raise
        except Exception as error:
            scene_index = scene_indices[index] if index < len(scene_indices) else "不明"
            logger.error(
                "画像処理中にエラーが発生しました（%s, index=%s, scene_index=%s）: %s",
                sensor_label,
                index,
                scene_index,
                error,
            )
            failures.append(
                {"sensor": sensor, "index": index, "scene_index": scene_index, "error": str(error)}
            )

    return results, failures, image_count


def run(
    config_path: Path = DEFAULT_CONFIG_PATH,
    output_csv_path: Path = DEFAULT_OUTPUT_CSV,
    export_enabled: bool = False,
    target_observation_datetimes: set[str] | None = None,
    native_grid: bool = False,
) -> None:
    """探索処理全体を実行する。

    Args:
        config_path (Path): 設定 CSV のパス。
        output_csv_path (Path): 結果 CSV の出力先。
        export_enabled (bool): エクスポート実行フラグ。
        target_observation_datetimes (set[str] | None):
            強制エクスポート対象の観測日時集合。
        native_grid (bool): Landsat の本来の格子で出力するか。
    """
    config = load_config(str(config_path))
    gee_project_id = load_gee_project_id(config_path)

    roi_path_text = str(config.get("roi_shapefile_path") or "").strip()
    if not roi_path_text:
        raise ValueError("設定CSVに roi_shapefile_path がありません。")

    start_date = config.get("start_date")
    end_date = config.get("end_date")
    if not start_date or not end_date:
        raise ValueError("設定CSVに start_date / end_date が必要です。")

    sensors = parse_sensors(config.get("sensors"))

    authenticate_gee(project_id=gee_project_id)
    roi = load_roi_from_shapefile(roi_path_text)
    band_names = get_target_band_names()

    logger.info("処理対象のセンサ: %s", ", ".join(sensors))
    logger.info("エクスポートモード: %s", "有効" if export_enabled else "無効")
    logger.info(
        "出力の格子: %s",
        "Landsat の本来の格子"
        if native_grid
        else f"EPSG:{config.get('output_epsg', WGS84_EPSG)}・30 m",
    )
    if target_observation_datetimes:
        logger.info(
            "強制エクスポート対象: %s",
            ", ".join(sorted(target_observation_datetimes)),
        )

    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    image_counts: dict[str, int] = {}
    for sensor in sensors:
        sensor_results, sensor_failures, sensor_image_count = process_sensor_scenes(
            sensor=sensor,
            roi=roi,
            config=config,
            band_names=band_names,
            export_enabled=export_enabled,
            target_observation_datetimes=target_observation_datetimes,
            native_grid=native_grid,
        )
        results.extend(sensor_results)
        failures.extend(sensor_failures)
        image_counts[sensor] = sensor_image_count

    if sum(image_counts.values()) == 0:
        logger.warning("対象画像が0件のため処理を終了します。")
        return

    # 失敗シーンを黙って欠落させないよう、センサ別の件数と一覧を要約する
    logger.info("センサ別の処理結果:")
    for line in build_failure_summary_lines(image_counts, failures):
        logger.info(line)

    if not results:
        logger.warning("有効な探索結果が無いためCSV出力をスキップします。")
        return

    output_csv_path.parent.mkdir(parents=True, exist_ok=True)
    result_df = pd.DataFrame(results).sort_values("observation_datetime_utc").reset_index(drop=True)
    result_df.to_csv(output_csv_path, index=False, encoding="utf-8")

    eligible_count = int(result_df["export_eligible"].sum())
    exported_count = int(result_df["exported"].sum())
    logger.info("探索完了: %s 件", len(result_df))
    logger.info("エクスポート候補件数: %s 件", eligible_count)
    logger.info("実際にエクスポートした件数: %s 件", exported_count)
    logger.info("探索結果CSV: %s", output_csv_path)


EFFECTIVE_ROI_COVERAGE_SOURCE_COLUMNS = (
    "scene_coverage_ratio",
    "lst_valid_pixel_ratio",
    "indices_valid_pixel_ratio",
)
EFFECTIVE_ROI_COVERAGE_OUTPUT_COLUMNS = (
    "lst_effective_roi_coverage",
    "indices_effective_roi_coverage",
    "effective_roi_coverage",
)


def add_effective_roi_coverage_columns(results_df: pd.DataFrame) -> pd.DataFrame:
    """探索結果DataFrameへ実効ROIカバー率3列を追加する。

    Args:
        results_df (pd.DataFrame): `scene_coverage_ratio` / `lst_valid_pixel_ratio` /
            `indices_valid_pixel_ratio` を含む探索結果。

    Returns:
        pd.DataFrame: 実効ROIカバー率3列を追加したDataFrame（行順は変更しない）。

    Raises:
        ValueError: 実効ROIカバー率の算出に必要な列が不足している場合。
    """
    missing_columns = [
        column_name
        for column_name in EFFECTIVE_ROI_COVERAGE_SOURCE_COLUMNS
        if column_name not in results_df.columns
    ]
    if missing_columns:
        raise ValueError(f"実効ROIカバー率の算出に必要な列が不足しています: {missing_columns}")

    augmented_df = results_df.copy()
    if augmented_df.empty:
        # 0行の場合 DataFrame.apply は関数を1度も呼ばず元の列をそのまま返すため、
        # 出力列が欠けたままにならないよう空のfloat列として明示的に追加する。
        for column_name in EFFECTIVE_ROI_COVERAGE_OUTPUT_COLUMNS:
            augmented_df[column_name] = pd.Series(dtype="float64")
        return augmented_df

    effective_columns_df = augmented_df.apply(
        lambda row: build_effective_roi_coverage_result(
            row["scene_coverage_ratio"],
            row["lst_valid_pixel_ratio"],
            row["indices_valid_pixel_ratio"],
        ),
        axis=1,
        result_type="expand",
    )
    for column_name in EFFECTIVE_ROI_COVERAGE_OUTPUT_COLUMNS:
        augmented_df[column_name] = effective_columns_df[column_name]
    return augmented_df


def run_rerank_only(
    results_csv_path: Path = DEFAULT_OUTPUT_CSV,
    ranking_csv_path: Path = DEFAULT_RANKING_CSV,
) -> None:
    """GEEへ接続せず、既存の探索結果CSVから実効ROIカバー率を算出し直す。

    既存の探索結果CSV（`results_csv_path`）へ実効ROIカバー率3列を追加した上で
    上書き保存し、`effective_roi_coverage` 降順に並べ替えたランキングCSVを
    `ranking_csv_path` へ出力する。GEEへの接続は行わない。

    Args:
        results_csv_path (Path): 探索結果CSVのパス（列追加のうえ上書きする）。
        ranking_csv_path (Path): ランキングCSVの出力先。

    Raises:
        FileNotFoundError: `results_csv_path` が存在しない場合。
        ValueError: `results_csv_path` に必須列（`scene_coverage_ratio` 等）が
            不足している場合、または `results_csv_path` と `ranking_csv_path` が
            同一パスの場合（後者の書き込みが前者を上書きし、既存行順を保つ要件が
            崩れるため）。
    """
    if not results_csv_path.exists():
        raise FileNotFoundError(f"探索結果CSVが見つかりません: {results_csv_path}")
    if results_csv_path.resolve() == ranking_csv_path.resolve():
        raise ValueError("結果CSVとランキングCSVには異なるパスを指定してください。")

    # 既定の高速パーサーは浮動小数点値を round-trip 精度で読まないため、
    # 既存列の値が最終桁でわずかに変化しうる。既存行は変更しない前提のため
    # float_precision="round_trip" で読み込み、値の同一性を保つ。
    results_df = pd.read_csv(results_csv_path, float_precision="round_trip")
    augmented_df = add_effective_roi_coverage_columns(results_df)
    augmented_df.to_csv(results_csv_path, index=False, encoding="utf-8")
    logger.info("実効ROIカバー率列を追加しました: %s", results_csv_path)

    ranked_df = augmented_df.sort_values("effective_roi_coverage", ascending=False).reset_index(
        drop=True
    )
    ranking_csv_path.parent.mkdir(parents=True, exist_ok=True)
    ranked_df.to_csv(ranking_csv_path, index=False, encoding="utf-8")
    logger.info("ランキングCSVを出力しました: %s", ranking_csv_path)


def main() -> None:
    """エントリーポイント。"""
    configure_logging()
    args = parse_arguments()

    if args.rerank_only:
        run_rerank_only(
            results_csv_path=args.output_csv_path,
            ranking_csv_path=args.ranking_csv_path,
        )
        return

    target_observation_datetimes = None
    if args.target_observation_datetimes:
        target_observation_datetimes = {
            observation_datetime.strip()
            for observation_datetime in args.target_observation_datetimes
            if observation_datetime.strip()
        }
    run(
        config_path=args.config_path,
        output_csv_path=args.output_csv_path,
        export_enabled=args.export,
        target_observation_datetimes=target_observation_datetimes,
        native_grid=args.native_grid,
    )


if __name__ == "__main__":
    main()
