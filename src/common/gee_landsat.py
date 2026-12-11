"""GEE の Landsat 処理の共通部品（設定・ROI の読み込み・雲マスク・出力名・統計）。"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import ee
import geopandas as gpd
import numpy as np
import pandas as pd

from src.common.config import WGS84_EPSG
from src.landsat.landsat_sensor import DEFAULT_SENSOR, get_sensor_label

logger = logging.getLogger(__name__)


def load_config(csv_path: str) -> dict:
    """設定ファイル（CSV）を読み込む

    Args:
        csv_path: 設定CSVファイルのパス

    Returns:
        設定情報を含む辞書

    Raises:
        FileNotFoundError: CSVファイルが存在しない場合
        ValueError: CSVの形式が不正な場合
    """
    csv_path = Path(csv_path)
    if not csv_path.exists():
        raise FileNotFoundError(f"設定ファイルが存在しません: {csv_path}")

    try:
        df = pd.read_csv(csv_path, encoding="utf-8")
        if len(df) == 0:
            raise ValueError("設定ファイルが空です")

        config = df.iloc[0].to_dict()
        logger.info("設定ファイルの内容: %s", config)
        return config
    except Exception as e:
        logger.error("設定ファイルの読み込みに失敗しました: %s", e)
        raise


def load_roi_from_shapefile(shapefile_path: str) -> ee.Geometry:
    """ShapefileからROIを読み込み、GEE用Geometryに変換する。

    本関数は特定列（例: TinhThanh）への依存を持たず、
    単一ポリゴンROI・複数ポリゴンROIのどちらも扱えるようにする。

    Args:
        shapefile_path: Shapefileのパス

    Returns:
        ee.Geometry: GEEで利用可能なROIジオメトリ。

    Raises:
        FileNotFoundError: Shapefileが存在しない場合
    """
    shp_path = Path(shapefile_path)
    if not shp_path.exists():
        raise FileNotFoundError(f"Shapefileが存在しません: {shapefile_path}")

    try:
        boundary_df = gpd.read_file(shapefile_path)
        if boundary_df.empty:
            raise ValueError("Shapefileに有効な地物がありません。")

        # GEEで扱いやすいよう、必要時のみWGS84へ変換する。
        if boundary_df.crs is None:
            raise ValueError("ShapefileのCRSが未定義です。")
        if boundary_df.crs.to_epsg() != WGS84_EPSG:
            boundary_df = boundary_df.to_crs(epsg=WGS84_EPSG)
            logger.info("ROIをEPSG:4326に再投影しました")

        if len(boundary_df) == 1:
            roi_geom = boundary_df.geometry.iloc[0]
            logger.info("ROIの読み込み完了（単一地物）")
        else:
            # 複数地物は1つのROIとして扱うため統合する。
            roi_geom = boundary_df.geometry.union_all()
            logger.info("ROIの読み込み完了（複数地物を統合, 件数: %s）", len(boundary_df))

        ee_geom = ee.Geometry(roi_geom.__geo_interface__)
        return ee_geom
    except Exception as e:
        logger.error("ROIの読み込みに失敗しました: %s", e)
        raise


def cloud_mask(image: ee.Image) -> ee.Image:
    """雲・雲の影・巻雲・雪をマスクする

    QA_PIXEL の bit 2（Cirrus）・bit 3（Cloud）・bit 4（Cloud Shadow）・bit 5（Snow）が
    すべて 0 の画素を残す。
    ビット定義は USGS「Landsat Collection 2 Quality Assessment Bands」による。

    原典 cloudmask.js の sr は bit 3・bit 4 のみを用いるが、本研究では bit 2・bit 5 も除外する
    （原典からの意図的な差分）。原典の条件では LST が極端に低い画素（-100°C 前後）が残り、
    その画素に Snow・Cirrus のフラグが立っていたことを検証で確認したためである
    （低温の雲が雪・氷と判定されたと推定される）。

    Args:
        image: Landsat 8 / Landsat 9 Collection 2 Level-2画像（QA_PIXELのビット定義は共通）

    Returns:
        マスク適用済み画像
    """
    qa = image.select("QA_PIXEL")
    # ビット2: 巻雲 (Cirrus, 0=巻雲なし)
    cirrus = qa.bitwiseAnd(1 << 2).eq(0)
    # ビット3: 雲 (Cloud, 0=雲なし)
    cloud = qa.bitwiseAnd(1 << 3).eq(0)
    # ビット4: 雲の影 (Cloud Shadow, 0=影なし)
    shadow = qa.bitwiseAnd(1 << 4).eq(0)
    # ビット5: 雪 (Snow, 0=雪なし)。対象地域では低温の雲の誤判定と考えられるため除外する
    snow = qa.bitwiseAnd(1 << 5).eq(0)

    return image.updateMask(cirrus.And(cloud).And(shadow).And(snow))


def get_matching_toa_image(image_sr: ee.Image, collection_toa: ee.ImageCollection) -> ee.Image:
    """SR画像に対応する同一シーンのTOA画像を取得する

    元の JavaScript 実装では `combine(..., true)` により、
    同一シーン ID を持つ SR/TOA のみを結合している。
    Python 版でも同じ前提を明示し、`system:index` で対応付ける。

    Args:
        image_sr: Surface Reflectance 画像
        collection_toa: TOA 画像コレクション

    Returns:
        対応する TOA 画像

    Raises:
        ValueError: 対応する TOA 画像が見つからない場合
    """
    scene_index = image_sr.get("system:index")
    matched_toa = collection_toa.filter(ee.Filter.eq("system:index", scene_index))
    match_count = matched_toa.size().getInfo()
    scene_index_text = ee.String(scene_index).getInfo()

    if match_count == 0:
        raise ValueError(
            f"SR画像に対応するTOA画像が見つかりません: system:index={scene_index_text}"
        )

    if match_count > 1:
        logger.warning(
            "同一system:indexに対して複数のTOA画像が見つかりました。"
            "先頭を採用します: system:index=%s, matches=%s",
            scene_index_text,
            match_count,
        )

    return ee.Image(matched_toa.first())


def calculate_pixel_stats(image: ee.Image, roi: ee.Geometry) -> dict:
    """ピクセル統計を計算（全体・有効ピクセル数）

    Args:
        image: LST計算済みの画像
        roi: 対象地域

    Returns:
        ピクセル統計情報
    """
    lst = image.select("LST")

    # 全体ピクセル数（マスクなし）
    total_pixels = ee.Number(
        lst.unmask()
        .reduceRegion(reducer=ee.Reducer.count(), geometry=roi, scale=30, maxPixels=1e9)
        .get("LST")
    )

    # 有効ピクセル数（マスク後）
    valid_pixels = ee.Number(
        lst.reduceRegion(reducer=ee.Reducer.count(), geometry=roi, scale=30, maxPixels=1e9).get(
            "LST"
        )
    )

    return {"total_pixels": total_pixels.getInfo(), "valid_pixels": valid_pixels.getInfo()}


def extract_statistics(image: ee.Image, roi: ee.Geometry) -> dict:
    """温度統計値を抽出

    Args:
        image: LST計算済みの画像（摂氏温度）
        roi: 対象地域

    Returns:
        統計値を含む辞書（摂氏温度）
    """
    lst = image.select("LST")

    # 統計値を計算（摂氏温度）
    stats = lst.reduceRegion(
        reducer=ee.Reducer.mean()
        .combine(ee.Reducer.min(), "", True)
        .combine(ee.Reducer.max(), "", True)
        .combine(ee.Reducer.stdDev(), "", True),
        geometry=roi,
        scale=30,
        maxPixels=1e9,
    )

    return {
        "mean": stats.get("LST_mean").getInfo(),
        "min": stats.get("LST_min").getInfo(),
        "max": stats.get("LST_max").getInfo(),
        "std": stats.get("LST_stdDev").getInfo(),
    }


def build_export_description(
    prefix: str, observation_datetime_utc: str, sensor: str = DEFAULT_SENSOR
) -> str:
    """エクスポートのタスク名・ファイル接頭辞を観測日時とセンサから作る

    既存の運用と互換な `{prefix}_{センサラベル}_{YYYYMMDD_HHMMSS}Z` 形式とする
    （例: `LST_Landsat8_20230707_032329Z`）。

    Args:
        prefix: 種別の接頭辞（`LST` または `INDICES`）
        observation_datetime_utc: 観測日時（UTC、`YYYY-MM-DDTHH:MM:SS` 形式）
        sensor: センサ名（"L8" / "L9"）

    Returns:
        タスク名・ファイル接頭辞

    Raises:
        ValueError: 未定義のセンサ名の場合
    """
    date_time_token = observation_datetime_utc.replace("-", "").replace(":", "").replace("T", "_")
    return f"{prefix}_{get_sensor_label(sensor)}_{date_time_token}Z"


def _normalize_config_value(value: object, default: str) -> str:
    """設定値を文字列として正規化する

    pandasで読み込んだNaNや空文字を安全に扱うための補助関数。

    Args:
        value: 設定値
        default: 既定値

    Returns:
        正規化済みの文字列
    """
    if value is None:
        return default

    if isinstance(value, float) and np.isnan(value):
        return default

    text = str(value).strip()
    if not text:
        return default

    return text


def _sanitize_drive_token(text: str) -> str:
    """Driveフォルダ名に使える文字列へ整形する"""
    normalized = text.lower().replace(" ", "_")
    normalized = re.sub(r"[^a-z0-9_-]", "_", normalized)
    normalized = re.sub(r"_+", "_", normalized).strip("_")
    return normalized or "unknown"


def build_drive_export_folder(config: dict, date_text: str) -> str:
    """Google Driveのエクスポート先フォルダ名を構築する

    優先順位:
    1. drive_export_folder が設定されていればその値を使用
    2. それ以外は city_name と日付から規則的に構築
    """
    explicit_folder = _normalize_config_value(config.get("drive_export_folder"), "")
    if explicit_folder:
        return explicit_folder

    drive_root = _normalize_config_value(config.get("drive_root_folder"), "MasterResearch_Data")
    city_name = _normalize_config_value(config.get("city_name"), "unknown_city")
    city_token = _sanitize_drive_token(city_name)
    year = date_text[:4]

    return f"{drive_root}_LST_{city_token}_{year}"
