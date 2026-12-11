"""GEE の衛星指標（NDVI 等）の計算の共通部品。"""

from __future__ import annotations

from typing import Any

import ee

from src.common.gee_landsat import (
    build_drive_export_folder,
)

# 正規化差分指標の定義表: 指標名 -> (バンドA, バンドB)。指標 = (A - B) / (A + B)
# SR_B3=GREEN, SR_B4=RED, SR_B5=NIR, SR_B6=SWIR1（Landsat 8 OLI / Landsat 9 OLI-2 で共通）
# MNDWIはXu (2006) の定義（GREENとSWIR1）。定義の順序が出力バンドの順序になる。
NORMALIZED_DIFFERENCE_DEFINITIONS: dict[str, tuple[str, str]] = {
    "NDVI": ("SR_B5", "SR_B4"),
    "NDBI": ("SR_B6", "SR_B5"),
    "NDWI": ("SR_B3", "SR_B5"),
    "MNDWI": ("SR_B3", "SR_B6"),
}


BASE_INDEX_BANDS = list(NORMALIZED_DIFFERENCE_DEFINITIONS)


# 分母のゼロ近傍を未定義として除外する閾値
DENOMINATOR_EPS = 1e-6


SR_SCALE_FACTOR = 0.0000275


SR_ADD_OFFSET = -0.2


# USGS FAQのCollection 2 Level-2 SR有効DN範囲（scale適用前）
SR_VALID_DN_MIN = 7273


SR_VALID_DN_MAX = 43636


def to_float_or_nan(value: Any) -> float:
    """値をfloatへ変換し、変換不能時はNaNを返す。

    Args:
        value (Any): 変換対象の値。

    Returns:
        float: 変換結果。Noneや変換不能値はNaN。
    """
    if value is None:
        return float("nan")

    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def get_target_band_names() -> list[str]:
    """算出対象バンド名の一覧を返す。

    Returns:
        list[str]: 算出対象の指標バンド名一覧（NDVI, NDBI, NDWI, MNDWI）。
    """
    return list(BASE_INDEX_BANDS)


def cloud_mask_sr(image: ee.Image) -> ee.Image:
    """USGS QA定義に基づき、品質不良ピクセルを除去する。

    参照:
    - USGS Landsat Collection 2 QA_PIXEL / QA_RADSAT
    - GEEデータカタログ LANDSAT/LC08/C02/T1_L2, LANDSAT/LC09/C02/T1_L2

    Args:
        image (ee.Image): Landsat 8 / Landsat 9 Collection 2 Level-2画像。

    Returns:
        ee.Image: Fill/雲/雲影/雪/飽和を除去した画像。
    """
    qa = image.select("QA_PIXEL")
    # QA_PIXEL bit定義（Landsat 8-9 Collection 2）
    # bit0: Fill, bit1: Dilated Cloud, bit2: Cirrus, bit3: Cloud,
    # bit4: Cloud Shadow, bit5: Snow
    no_fill = qa.bitwiseAnd(1 << 0).eq(0)
    no_dilated_cloud = qa.bitwiseAnd(1 << 1).eq(0)
    no_cirrus = qa.bitwiseAnd(1 << 2).eq(0)
    no_cloud = qa.bitwiseAnd(1 << 3).eq(0)
    no_shadow = qa.bitwiseAnd(1 << 4).eq(0)
    no_snow = qa.bitwiseAnd(1 << 5).eq(0)

    qa_mask = no_fill.And(no_dilated_cloud).And(no_cirrus).And(no_cloud).And(no_shadow).And(no_snow)

    # QA_RADSATは各バンドの飽和を示す。0のみ採用して飽和画素を除外する。
    no_saturation = image.select("QA_RADSAT").eq(0)

    return image.updateMask(qa_mask).updateMask(no_saturation)


def get_scaled_optical_bands(image: ee.Image) -> ee.Image:
    """SR光学バンドをUSGS仕様でスケーリングし、有効域のみ残す。

    USGS FAQで示されるCollection 2 Level-2 SRの有効DN範囲を使用し、
    物理的に不適切な反射率（スケーリング後で概ね0-1外）を除外する。

    Args:
        image (ee.Image): Landsat 8 / Landsat 9 Collection 2 Level-2画像。

    Returns:
        ee.Image: SR_B3, SR_B4, SR_B5, SR_B6のスケーリング済み画像。
    """
    optical_dn = image.select(["SR_B3", "SR_B4", "SR_B5", "SR_B6"])
    valid_dn_mask = optical_dn.gte(SR_VALID_DN_MIN).And(optical_dn.lte(SR_VALID_DN_MAX))
    optical_dn = optical_dn.updateMask(valid_dn_mask.reduce(ee.Reducer.allNonZero()))

    return optical_dn.multiply(SR_SCALE_FACTOR).add(SR_ADD_OFFSET)


def add_indices(image: ee.Image) -> ee.Image:
    """NDVI/NDBI/NDWI/MNDWIを追加する。

    都市構造パラメータ（衛星由来）の定義式:
        NDVI = (NIR - RED) / (NIR + RED)
        NDBI = (SWIR1 - NIR) / (SWIR1 + NIR)
        NDWI = (GREEN - NIR) / (GREEN + NIR)
        MNDWI = (GREEN - SWIR1) / (GREEN + SWIR1)

    各指標のバンドの組は NORMALIZED_DIFFERENCE_DEFINITIONS を正とする。

    Args:
        image (ee.Image): Landsat 8 / Landsat 9 Collection 2 Level-2画像。

    Returns:
        ee.Image: 定義表の順にNDVI/NDBI/NDWI/MNDWIバンドを追加した画像。
    """
    optical = get_scaled_optical_bands(image)

    # 数学的に分母0は未定義のため、ゼロ近傍を明示的に除外する。
    eps = ee.Number(DENOMINATOR_EPS)
    index_bands = []
    for index_name, (band_a, band_b) in NORMALIZED_DIFFERENCE_DEFINITIONS.items():
        value_a = optical.select(band_a)
        value_b = optical.select(band_b)
        denominator = value_a.add(value_b)
        index_bands.append(
            value_a.subtract(value_b)
            .divide(denominator)
            .updateMask(denominator.abs().gt(eps))
            .rename(index_name)
        )

    return image.addBands(index_bands)


def calculate_valid_pixel_ratio(
    image: ee.Image, roi: ee.Geometry, band_name: str = "NDVI"
) -> float:
    """対象バンドの有効ピクセル比（%）を算出する。

    Args:
        image (ee.Image): 指標バンドを含む画像。
        roi (ee.Geometry): 集計対象領域。
        band_name (str): 有効率判定に使用するバンド名。既定値はNDVI。

    Returns:
        float: 有効ピクセル比（0-100）。
    """
    band = image.select(band_name)

    total_pixels = ee.Number(
        band.unmask()
        .reduceRegion(
            reducer=ee.Reducer.count(),
            geometry=roi,
            scale=30,
            maxPixels=1e9,
        )
        .get(band_name)
    )
    valid_pixels = ee.Number(
        band.reduceRegion(
            reducer=ee.Reducer.count(),
            geometry=roi,
            scale=30,
            maxPixels=1e9,
        ).get(band_name)
    )

    total = float(total_pixels.getInfo() or 0)
    valid = float(valid_pixels.getInfo() or 0)
    if total == 0:
        return 0.0

    return (valid / total) * 100.0


def calculate_index_stats(
    image: ee.Image, roi: ee.Geometry, band_names: list[str]
) -> dict[str, float]:
    """指定した指標の平均・最小・最大・標準偏差を取得する。

    Args:
        image (ee.Image): 指標バンドを含む画像。
        roi (ee.Geometry): 統計量の計算領域。
        band_names (list[str]): 統計対象のバンド名一覧。

    Returns:
        dict[str, float]: 各バンドの mean/min/max/std を格納した辞書。
    """
    stats: dict[str, float] = {}

    for band in band_names:
        reduced = image.select(band).reduceRegion(
            reducer=ee.Reducer.mean()
            .combine(ee.Reducer.min(), sharedInputs=True)
            .combine(ee.Reducer.max(), sharedInputs=True)
            .combine(ee.Reducer.stdDev(), sharedInputs=True),
            geometry=roi,
            scale=30,
            maxPixels=1e9,
        )

        mean_value = reduced.get(f"{band}_mean").getInfo()
        min_value = reduced.get(f"{band}_min").getInfo()
        max_value = reduced.get(f"{band}_max").getInfo()
        std_value = reduced.get(f"{band}_stdDev").getInfo()

        stats[f"{band.lower()}_mean"] = to_float_or_nan(mean_value)
        stats[f"{band.lower()}_min"] = to_float_or_nan(min_value)
        stats[f"{band.lower()}_max"] = to_float_or_nan(max_value)
        stats[f"{band.lower()}_std"] = to_float_or_nan(std_value)

    return stats


def build_indices_drive_export_folder(config: dict[str, Any], date_text: str) -> str:
    """LST基準のフォルダ名規則を踏襲し、INDICES用へ変換する。

    Args:
        config (dict[str, Any]): 設定CSVから読み込んだ設定辞書。
        date_text (str): 対象日付（YYYY-MM-DD）。

    Returns:
        str: Google Driveの出力先フォルダ名。
    """
    lst_folder = build_drive_export_folder(config, date_text)

    if "LST" in lst_folder.upper():
        return lst_folder.replace("LST", "INDICES")

    if lst_folder.upper().endswith("_INDICES"):
        return lst_folder

    return f"{lst_folder}_INDICES"
