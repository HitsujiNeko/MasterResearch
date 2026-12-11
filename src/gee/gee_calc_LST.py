r"""
Google Earth Engineを使用したLandsat 8 / Landsat 9地表面温度（LST）計算プログラム

本プログラムは以下の論文の手法に基づく：
Ermida, S.L., Soares, P., Mantas, V., Göttsche, F.-M., Trigo, I.F., 2020.
Google Earth Engine open-source code for Land Surface Temperature estimation
from the Landsat series. Remote Sensing, 12 (9), 1471.
https://doi.org/10.3390/rs12091471

設定ファイルはdef main()内の
config_path = r"data\input\gee_calc_LST_info.csv"
で指定されたパスにあるCSVファイルを使用。

CSVファイルの例は以下の通り：
roi_shapefile_path,start_date,end_date,cloud_threshold,valid_pixel_threshold,output_epsg,lst_method,gee_project_id,city_name,drive_root_folder,drive_export_folder,sensors
data/gis/boundaries/hanoi/hanoi_ROI_EPSG4326.shp,2023-07-01,2023-08-31,30,50,4326,smw,YOUR_GCP_PROJECT_ID,hanoi,MasterResearch_Data,,L8;L9

`sensors` 列は処理するセンサを `;` 区切りで指定する（L8 / L9）。列がない・空欄の場合は
L8 のみを処理する。センサごとにコレクションを取得し、SMW 係数もセンサ別に切り替える。

"""

import logging
import warnings
from pathlib import Path

import ee
import pandas as pd
from tqdm import tqdm

from src.common.gee import authenticate_gee, load_gee_project_id
from src.common.gee_landsat import (
    build_drive_export_folder,
    build_export_description,
    calculate_pixel_stats,
    cloud_mask,
    extract_statistics,
    get_matching_toa_image,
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

# SMW手法モジュールをインポート
from src.landsat.lst_smw import calculate_lst_smw

logger = logging.getLogger(__name__)


def get_landsat_collection(
    start_date: str, end_date: str, roi: ee.Geometry, sensor: str = DEFAULT_SENSOR
) -> tuple:
    """指定センサのLandsatデータセットを取得（TOAとSRの両方）

    Args:
        start_date: 開始日（YYYY-MM-DD形式）
        end_date: 終了日（YYYY-MM-DD形式）
        roi: 対象地域
        sensor: センサ名（"L8" / "L9"）

    Returns:
        (TOAコレクション, SRコレクション)のタプル

    Raises:
        ValueError: 未定義のセンサ名の場合
    """
    # TOAコレクション（熱赤外バンドB10用）
    collection_toa = (
        ee.ImageCollection(get_collection_id(sensor, "toa"))
        .filterDate(start_date, end_date)
        .filterBounds(roi)
    )

    # SRコレクション（可視光・近赤外バンド用）
    collection_sr = (
        ee.ImageCollection(get_collection_id(sensor, "sr"))
        .filterDate(start_date, end_date)
        .filterBounds(roi)
        .map(cloud_mask)
    )

    # 件数の取得（getInfo）は呼び出し側で1回だけ行う
    return collection_toa, collection_sr


def calculate_lst_simple(image: ee.Image) -> ee.Image:
    """Simple手法でLST計算（スケーリング＋摂氏変換のみ）
    テスト用に残している
    Args:
        image: Landsat 8画像

    Returns:
        LSTバンドを追加した画像
    """
    # ST_B10バンドを選択してスケーリング
    temp_k = image.select("ST_B10").multiply(0.00341802).add(149.0)
    # ケルビンから摂氏に変換
    temp_c = temp_k.subtract(273.15).rename("LST")

    return image.addBands(temp_c)


def should_export(valid_pixel_ratio: float, threshold: float) -> bool:
    """エクスポート判定

    Args:
        valid_pixel_ratio: 有効ピクセル割合
        threshold: 閾値

    Returns:
        エクスポートすべきかどうか
    """
    return valid_pixel_ratio >= threshold


def save_results_to_csv(results: list[dict], output_path: str) -> None:
    """結果をCSVファイルに保存

    Args:
        results: 結果のリスト
        output_path: 出力CSVファイルのパス
    """
    df = pd.DataFrame(results)

    # 出力ディレクトリを作成
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    df.to_csv(output_path, index=False, encoding="utf-8")
    logger.info("結果を保存しました: %s", output_path)


def export_to_drive(
    image: ee.Image,
    description: str,
    folder: str,
    roi: ee.Geometry,
    scale: int,
    crs: str,
    observation_datetime_utc: str,
) -> None:
    """GeoTIFFをGoogle Driveにエクスポート

    Args:
        image: エクスポートする画像
        description: タスクの説明
        folder: Google Driveの出力先フォルダ名
        roi: 対象地域
        scale: 解像度（メートル）
        crs: 座標参照系（例: 'EPSG:32648'）
    """
    image_with_metadata = image.select("LST").set(
        {"observation_datetime_utc": observation_datetime_utc}
    )

    task = ee.batch.Export.image.toDrive(
        image=image_with_metadata,
        description=description,
        folder=folder,
        fileNamePrefix=description,
        scale=scale,
        region=roi,
        crs=crs,
        fileFormat="GeoTIFF",
        maxPixels=1e9,
    )

    task.start()
    logger.info("エクスポートのタスクを開始しました: %s -> Drive フォルダ: %s", description, folder)


def process_image(
    image_sr: ee.Image,
    image_toa: ee.Image,
    config: dict,
    roi: ee.Geometry,
    sensor: str = DEFAULT_SENSOR,
) -> tuple[ee.Image, dict]:
    """画像処理（手法に応じて分岐）

    Args:
        image_sr: Landsat 8 / Landsat 9 Surface Reflectance画像
        image_toa: Landsat 8 / Landsat 9 TOA画像（B10バンド用）
        config: 設定情報
        roi: 対象地域
        sensor: 画像の取得元センサ名（"L8" / "L9"）。SMW係数と出力名の選択に用いる

    Returns:
        処理済み画像と統計情報のタプル
    """
    lst_method = config["lst_method"]

    # LST計算（手法に応じて分岐）
    if lst_method == "simple":
        image = calculate_lst_simple(image_sr)
    elif lst_method == "smw":
        image = calculate_lst_smw(image_sr, image_toa, roi, sensor=sensor)
    else:
        raise ValueError(f"未対応の LST 手法です: {lst_method}")

    # 日付と観測日時（UTC）と雲量を取得（SRから）
    observation_datetime_utc = (
        ee.Date(image.get("system:time_start")).format("YYYY-MM-dd'T'HH:mm:ss").getInfo()
    )
    date = observation_datetime_utc[:10]
    cloud_cover = image.get("CLOUD_COVER").getInfo()

    # ピクセル統計を計算
    pixel_stats = calculate_pixel_stats(image, roi)
    total_pixels = pixel_stats["total_pixels"]
    valid_pixels = pixel_stats["valid_pixels"]
    valid_pixel_ratio = (valid_pixels / total_pixels * 100) if total_pixels > 0 else 0

    # 温度統計を計算
    temp_stats = extract_statistics(image, roi)

    # 結果を統合
    result = {
        "date": date,
        "observation_datetime_utc": observation_datetime_utc,
        "satellite": get_sensor_label(sensor),
        "mean_temp_c": temp_stats["mean"],
        "min_temp_c": temp_stats["min"],
        "max_temp_c": temp_stats["max"],
        "std_temp_c": temp_stats["std"],
        "total_pixels": total_pixels,
        "valid_pixels": valid_pixels,
        "valid_pixel_ratio": valid_pixel_ratio,
        "cloud_cover": cloud_cover,
        "exported": False,
        "drive_folder": "",
    }

    # エクスポート判定
    if should_export(valid_pixel_ratio, config["valid_pixel_threshold"]):
        result["exported"] = True
        # エクスポート
        description = build_export_description("LST", observation_datetime_utc, sensor)
        crs = f"EPSG:{int(config['output_epsg'])}"
        drive_folder = build_drive_export_folder(config, date)
        result["drive_folder"] = drive_folder
        export_to_drive(image, description, drive_folder, roi, 30, crs, observation_datetime_utc)

    return image, result


def process_sensor(sensor: str, config: dict, roi: ee.Geometry) -> tuple[list[dict], int]:
    """1センサ分のコレクションを取得し、各画像のLSTを算出する

    Args:
        sensor: センサ名（"L8" / "L9"）
        config: 設定情報
        roi: 対象地域

    Returns:
        (結果のリスト, コレクションの画像数) のタプル。処理に失敗した画像は
        結果に含めずログに記録するため、結果の件数は画像数以下になる
    """
    sensor_label = get_sensor_label(sensor)
    collection_toa, collection_sr = get_landsat_collection(
        config["start_date"], config["end_date"], roi, sensor=sensor
    )

    # 画像リストを取得
    image_list_sr = collection_sr.toList(collection_sr.size())
    count = collection_sr.size().getInfo()

    if count == 0:
        logger.warning("ROI内に利用可能な%s画像がありません。", sensor_label)
        return [], 0

    # 各画像を処理
    results = []
    logger.info(
        "%s: %s 個の画像を %s 手法で処理します...", sensor_label, count, config["lst_method"]
    )

    with warnings.catch_warnings():
        # NCEP_RE/surface_wv に由来する既知の deprecation 警告を
        # 画像処理中のみ抑制し、他のRuntimeWarning等は維持する。
        warnings.simplefilter("ignore", DeprecationWarning)
        for i in tqdm(range(count), desc=f"{sensor_label}の画像を処理中"):
            try:
                image_sr = ee.Image(image_list_sr.get(i))
                image_toa = get_matching_toa_image(image_sr, collection_toa)
                _, result = process_image(image_sr, image_toa, config, roi, sensor=sensor)
                results.append(result)

                # 統計値がNoneの場合の処理
                mean_str = (
                    f"{result['mean_temp_c']:.2f}°C" if result["mean_temp_c"] is not None else "N/A"
                )
                logger.info(
                    "%s %s を処理しました: 平均=%s, 有効ピクセル=%.1f%%",
                    sensor_label,
                    result["date"],
                    mean_str,
                    result["valid_pixel_ratio"],
                )
            except Exception as e:  # 1画像の失敗で全体を止めない
                logger.exception(
                    "%s 画像 %s の処理中にエラーが発生しました: %s", sensor_label, i, e
                )
                continue

    return results, count


def main(argv: list[str] | None = None) -> None:
    """メイン処理

    Args:
        argv: 使わない。このスクリプトは引数を持たず、main の形を雛形にそろえるために受け取る。
    """
    configure_logging()
    # NCEP_RE/surface_wv はGEE側で廃止予告済みだが、
    # SMW法の既存再現性確保のため現時点では継続利用する。
    # 実行時ログを過度に汚さないよう、当該警告のみ抑制する。
    warnings.filterwarnings(
        "ignore",
        message=r"[\s\S]*Attention required for NCEP_RE/surface_wv![\s\S]*",
        category=DeprecationWarning,
        module=r"ee\.deprecation",
    )
    try:
        # 設定ファイル読み込み
        logger.info("LST計算プログラムを開始します...")
        config_path = r"data\input\gee_calc_LST_info.csv"
        config = load_config(config_path)

        # GEE認証
        gee_project_id = load_gee_project_id(Path(config_path))
        authenticate_gee(gee_project_id)

        # ROI読み込み
        roi_path_text = str(config.get("roi_shapefile_path") or "").strip()
        if not roi_path_text:
            raise ValueError("設定CSVに roi_shapefile_path がありません。")
        roi = load_roi_from_shapefile(roi_path_text)

        # センサごとにデータセット（TOAとSR）を取得して処理する
        sensors = parse_sensors(config.get("sensors"))
        logger.info("処理対象のセンサ: %s", ", ".join(sensors))

        results = []
        total_count = 0
        for sensor in sensors:
            sensor_results, sensor_count = process_sensor(sensor, config, roi)
            results.extend(sensor_results)
            total_count += sensor_count

        if total_count == 0:
            logger.warning("ROI内に利用可能なLandsat画像がありません。終了します。")
            return

        # 複数センサの結果を観測日時順に並べる
        results.sort(key=lambda result: result["observation_datetime_utc"])

        # 結果をCSVに保存
        output_path = r"data\output\gee_calc_LST_results.csv"
        save_results_to_csv(results, output_path)

        # サマリー表示
        exported_count = sum(1 for r in results if r["exported"])
        logger.info("\n%s", "=" * 60)
        logger.info("処理が完了しました！")
        logger.info("処理した画像の総数: %s", len(results))
        logger.info("Google Driveにエクスポートされた画像数: %s", exported_count)
        logger.info("結果が保存されたパス: %s", output_path)
        logger.info("%s\n", "=" * 60)

    except Exception as e:
        logger.error("プログラムが失敗しました: %s", e)
        raise


if __name__ == "__main__":
    main()
