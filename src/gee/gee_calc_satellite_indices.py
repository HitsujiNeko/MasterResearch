"""Google Earth Engineを使用したLandsat 8 / Landsat 9衛星指標算出プログラム。

本プログラムは、Landsat 8 / Landsat 9 Collection 2 Level-2（SR）を用いて
以下の衛星指標を算出する。

- 算出指標: NDVI, NDBI, NDWI, MNDWI
- 対象センサ: 設定CSVの `sensors` 列（`;` 区切り、例: `L8;L9`）。列がない・空欄の
  場合は L8 のみ。Landsat 9（OLI-2）の SR バンド構成は Landsat 8 と同一のため、
  指標の定義・スケーリングはセンサによらず共通とする

主な出力:
1. 画像ごとの統計量CSV
2. 指標バンドを含むGeoTIFF（Google Driveへ出力）

設計方針:
- 設定読込とROI読込は src/common/gee_landsat.py、指標の算出とDriveフォルダ命名は
  src/common/gee_indices.py、認証は src/common/gee.py を使う
- 指標の算出から出力までの流れは本ファイルが担う
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import ee
import pandas as pd
from tqdm import tqdm

from src.common.config import PROJECT_ROOT, WGS84_EPSG
from src.common.gee import authenticate_gee, load_gee_project_id
from src.common.gee_indices import (
    add_indices,
    build_indices_drive_export_folder,
    calculate_index_stats,
    calculate_valid_pixel_ratio,
    cloud_mask_sr,
    get_target_band_names,
    to_float_or_nan,
)
from src.common.gee_landsat import (
    build_export_description,
    load_config,
    load_roi_from_shapefile,
)
from src.common.log_setup import configure_logging
from src.landsat.landsat_sensor import (
    DEFAULT_SENSOR,
    get_collection_id,
    get_sensor_label,
    parse_sensors,
)

DEFAULT_CONFIG_PATH = PROJECT_ROOT / "data" / "input" / "gee_calc_LST_info.csv"
DEFAULT_OUTPUT_CSV = PROJECT_ROOT / "data" / "output" / "gee_calc_indices_results.csv"


logger = logging.getLogger(__name__)


def get_landsat_sr_collection(
    start_date: str,
    end_date: str,
    roi: ee.Geometry,
    sensor: str = DEFAULT_SENSOR,
) -> ee.ImageCollection:
    """期間とROIで指定センサのLandsat SRコレクションを取得する。

    Args:
        start_date (str): 取得開始日（YYYY-MM-DD）。
        end_date (str): 取得終了日（YYYY-MM-DD）。
        roi (ee.Geometry): 解析対象の領域。
        sensor (str): センサ名（"L8" / "L9"）。

    Returns:
        ee.ImageCollection: 雲マスクと指標バンド付与を行った画像コレクション。

    Raises:
        ValueError: 未定義のセンサ名の場合。
    """

    def add_indices_map(image: ee.Image) -> ee.Image:
        return add_indices(image)

    collection = (
        ee.ImageCollection(get_collection_id(sensor, "sr"))
        .filterDate(start_date, end_date)
        .filterBounds(roi)
        .map(cloud_mask_sr)
        .map(add_indices_map)
    )

    # 件数の取得（getInfo）は呼び出し側で1回だけ行う
    return collection


def export_indices_to_drive(
    image: ee.Image,
    roi: ee.Geometry,
    output_epsg: int,
    folder_name: str,
    description: str,
    observation_datetime_utc: str,
    band_names: list[str],
    scale_m: int = 30,
) -> None:
    """指定バンドをGoogle DriveへGeoTIFF出力する。

    Args:
        image (ee.Image): エクスポート対象画像。
        roi (ee.Geometry): エクスポート領域。
        output_epsg (int): 出力座標系EPSGコード。
        folder_name (str): Google Driveの出力先フォルダ名。
        description (str): GEEタスク名と出力ファイル接頭辞。
        band_names (list[str]): 出力対象バンド一覧。
        scale_m (int): 出力解像度（メートル）。既定値30。

    Returns:
        None: GEEの非同期エクスポートタスクを起動する。
    """
    image_with_metadata = (
        image.clip(roi)
        .select(band_names)
        .set({"observation_datetime_utc": observation_datetime_utc})
    )

    task = ee.batch.Export.image.toDrive(
        image=image_with_metadata,
        description=description,
        folder=folder_name,
        fileNamePrefix=description,
        region=roi,
        scale=scale_m,
        crs=f"EPSG:{output_epsg}",
        maxPixels=1e13,
        fileFormat="GeoTIFF",
    )
    task.start()
    logger.info("エクスポートのタスクを開始しました: %s -> %s", description, folder_name)


def process_image(
    image: ee.Image,
    roi: ee.Geometry,
    config: dict[str, Any],
    band_names: list[str],
    sensor: str = DEFAULT_SENSOR,
) -> dict[str, Any]:
    """1画像分の統計計算とエクスポート判定を行う。

    Args:
        image (ee.Image): 処理対象の1シーン画像。
        roi (ee.Geometry): 集計・出力対象の領域。
        config (dict[str, Any]): 設定CSVから読み込んだ設定辞書。
        band_names (list[str]): 指標算出と出力に使用するバンド一覧。
        sensor (str): 画像の取得元センサ名（"L8" / "L9"）。出力名と結果の列に用いる。

    Returns:
        dict[str, Any]: 日付、センサ、雲量、有効率、統計量、エクスポート可否を含む結果辞書。
    """
    observation_datetime_utc = (
        ee.Date(image.get("system:time_start")).format("YYYY-MM-dd'T'HH:mm:ss").getInfo()
    )
    date_text = observation_datetime_utc[:10]

    cloud_cover = image.get("CLOUD_COVER")
    cloud_cover_info = cloud_cover.getInfo() if cloud_cover is not None else None
    cloud_cover_value = to_float_or_nan(cloud_cover_info)

    valid_ratio = calculate_valid_pixel_ratio(image, roi, band_name="NDVI")
    stats = calculate_index_stats(image, roi, band_names=band_names)

    output_epsg = int(config.get("output_epsg", WGS84_EPSG))
    valid_threshold = float(config.get("valid_pixel_threshold", 50))
    drive_folder = build_indices_drive_export_folder(config, date_text)

    exported = False
    if valid_ratio >= valid_threshold:
        description = build_export_description("INDICES", observation_datetime_utc, sensor)
        export_indices_to_drive(
            image=image,
            roi=roi,
            output_epsg=output_epsg,
            folder_name=drive_folder,
            description=description,
            observation_datetime_utc=observation_datetime_utc,
            band_names=band_names,
            scale_m=30,
        )
        exported = True

    result = {
        "date": date_text,
        "observation_datetime_utc": observation_datetime_utc,
        "satellite": get_sensor_label(sensor),
        "cloud_cover": cloud_cover_value,
        "valid_pixel_ratio": valid_ratio,
        "exported": exported,
        "drive_folder": drive_folder,
    }
    result.update(stats)
    return result


def process_sensor(
    sensor: str,
    roi: ee.Geometry,
    config: dict[str, Any],
    band_names: list[str],
) -> tuple[list[dict[str, Any]], int]:
    """1センサ分のSRコレクションを取得し、各画像の指標統計を算出する。

    Args:
        sensor (str): センサ名（"L8" / "L9"）。
        roi (ee.Geometry): 集計・出力対象の領域。
        config (dict[str, Any]): 設定CSVから読み込んだ設定辞書（start_date / end_date を含む）。
        band_names (list[str]): 指標算出と出力に使用するバンド一覧。

    Returns:
        tuple[list[dict[str, Any]], int]: (結果辞書のリスト, コレクションの画像数)。
            処理に失敗した画像は結果に含めずログに記録する。
    """
    collection = get_landsat_sr_collection(
        start_date=config["start_date"],
        end_date=config["end_date"],
        roi=roi,
        sensor=sensor,
    )
    image_count = int(collection.size().getInfo())
    logger.info("対象期間内の画像数（%s）: %s", get_sensor_label(sensor), image_count)
    if image_count == 0:
        logger.warning("対象画像が0件です（%s）。", get_sensor_label(sensor))
        return [], 0

    image_list = collection.toList(image_count)
    results: list[dict[str, Any]] = []

    for index in tqdm(range(image_count), desc=f"衛星指標を処理中（{get_sensor_label(sensor)}）"):
        image = ee.Image(image_list.get(index))
        try:
            results.append(process_image(image, roi, config, band_names=band_names, sensor=sensor))
        except Exception as error:  # 1画像の失敗で全体を止めない
            logger.exception(
                "画像処理中にエラーが発生しました（%s, index=%s）: %s",
                get_sensor_label(sensor),
                index,
                error,
            )

    return results, image_count


def run(
    config_path: Path = DEFAULT_CONFIG_PATH, output_csv_path: Path = DEFAULT_OUTPUT_CSV
) -> None:
    """衛星指標算出処理を実行する。

    Args:
        config_path (Path): 設定CSVファイルのパス。
        output_csv_path (Path): 結果CSVの出力パス。

    Returns:
        None: 指標算出、統計集計、必要時のDrive出力を実行する。
    """
    config = load_config(str(config_path))

    gee_project_id = load_gee_project_id(config_path)

    band_names = get_target_band_names()
    logger.info("算出対象バンド: %s", ", ".join(band_names))

    authenticate_gee(project_id=gee_project_id)

    roi_path_text = str(config.get("roi_shapefile_path") or "").strip()
    if not roi_path_text:
        raise ValueError("設定CSVに roi_shapefile_path がありません。")

    roi = load_roi_from_shapefile(roi_path_text)

    start_date = config.get("start_date")
    end_date = config.get("end_date")
    if not start_date or not end_date:
        raise ValueError("設定CSVに start_date / end_date が必要です。")

    sensors = parse_sensors(config.get("sensors"))
    logger.info("処理対象のセンサ: %s", ", ".join(sensors))

    results: list[dict[str, Any]] = []
    total_image_count = 0
    for sensor in sensors:
        sensor_results, sensor_image_count = process_sensor(sensor, roi, config, band_names)
        results.extend(sensor_results)
        total_image_count += sensor_image_count

    if total_image_count == 0:
        logger.warning("対象画像が0件のため処理を終了します。")
        return

    if not results:
        logger.warning("有効な処理結果が無いためCSV出力をスキップします。")
        return

    output_csv_path.parent.mkdir(parents=True, exist_ok=True)
    result_df = pd.DataFrame(results)
    # 複数センサの結果を観測日時順に並べる（同日内の順序も一意に定める）
    result_df = result_df.sort_values("observation_datetime_utc", kind="stable").reset_index(
        drop=True
    )
    result_df.to_csv(output_csv_path, index=False, encoding="utf-8")

    exported_count = int(result_df["exported"].sum())
    logger.info("処理完了: %s 件", len(result_df))
    logger.info("エクスポート対象件数: %s 件", exported_count)
    logger.info("結果CSV: %s", output_csv_path)


def main(argv: list[str] | None = None) -> None:
    """エントリーポイント。

    Args:
        argv: 使わない。このスクリプトは引数を持たず、main の形を雛形にそろえるために受け取る。

    Returns:
        None: run関数を実行する。
    """
    configure_logging()
    run()


if __name__ == "__main__":
    main()
