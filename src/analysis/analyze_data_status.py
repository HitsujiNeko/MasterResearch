"""
GISデータとLSTデータの詳細分析スクリプト（統合版）
目的：データ整備状況記録に必要な情報を収集
"""

import json
import logging
import warnings
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd

from src.common.config import HANOI_VN2000_CRS, HANOI_VN2000_EPSG, WGS84_EPSG
from src.common.log_setup import configure_logging

logger = logging.getLogger(__name__)


def analyze_gis_data() -> dict[str, Any]:
    """GISデータ（gpkg）の分析"""
    merge_dir = Path("整備データ/merge")
    suffixes = ["CS", "DC", "DH", "GT", "RG", "TH", "TV"]

    print("=" * 80)
    print("GISデータ分析")
    print("=" * 80)

    gis_results = {}

    for suffix in suffixes:
        gpkg_file = merge_dir / f"merge_{suffix}.gpkg"
        if not gpkg_file.exists():
            continue

        print(f"\n【{suffix}】 {gpkg_file.name}")

        try:
            # ファイル情報
            file_size_mb = gpkg_file.stat().st_size / (1024 * 1024)
            print(f"  サイズ: {file_size_mb:.2f} MB")

            # データ読込（geometryのみ、テキスト属性はスキップ）
            try:
                gdf = gpd.read_file(str(gpkg_file), encoding="utf-8", ignore_geometry=False)
            except UnicodeDecodeError:
                # エンコーディングエラー時は、latin1で試行
                try:
                    gdf = gpd.read_file(str(gpkg_file), encoding="latin1")
                except Exception as e:  # noqa: BLE001 - 失敗の型を問わず fiona の直接読込を試す
                    logger.warning(
                        "%s の latin1 での読込にも失敗（%s）。fionaで直接読込を試行します。",
                        gpkg_file.name,
                        e,
                    )
                    # 最終手段：fionaで直接読み込み、geometryのみ取得
                    import fiona

                    features = []
                    with fiona.open(str(gpkg_file)) as src:
                        for feat in src:
                            features.append(feat)
                    gdf = gpd.GeoDataFrame.from_features(features)

            # CRS情報
            crs_str = str(gdf.crs) if gdf.crs else "未定義"
            crs_epsg = gdf.crs.to_epsg() if gdf.crs else None

            print(f"  CRS: {crs_str[:60]}")
            if crs_epsg:
                print(f"  EPSG: {crs_epsg}")
            else:
                print("  EPSG: 未定義（ローカル座標系の可能性）")

            # 地物数
            print(f"  地物数: {len(gdf):,}")

            # ジオメトリタイプ
            geom_types = gdf.geometry.geom_type.value_counts()
            print("  ジオメトリタイプ:")
            for gt, count in geom_types.items():
                print(f"    - {gt}: {count:,}")

            # 空間範囲
            bounds = gdf.total_bounds
            print("  空間範囲（投影座標）:")
            print(f"    X: {bounds[0]:.2f} ～ {bounds[2]:.2f}")
            print(f"    Y: {bounds[1]:.2f} ～ {bounds[3]:.2f}")

            # WGS84への変換を試行
            bounds_wgs84 = None
            crs_assumed = None
            if crs_epsg:
                if crs_epsg != WGS84_EPSG:
                    try:
                        gdf_wgs84 = gdf.to_crs(epsg=WGS84_EPSG)
                        bounds_wgs84 = gdf_wgs84.total_bounds
                        print("  空間範囲（WGS84）:")
                        print(f"    経度: {bounds_wgs84[0]:.6f} ～ {bounds_wgs84[2]:.6f}")
                        print(f"    緯度: {bounds_wgs84[1]:.6f} ～ {bounds_wgs84[3]:.6f}")
                    except Exception as e:  # noqa: BLE001 - 変換に失敗しても残りの情報は記録する
                        logger.warning("%s のWGS84変換に失敗しました: %s", gpkg_file.name, e)
            else:
                # CRS未定義の場合、座標範囲からVN-2000 (EPSG:5897)と推定して変換
                if 400000 < bounds[0] < 800000 and 1500000 < bounds[1] < 2500000:
                    try:
                        print("  → 座標範囲からEPSG:5897 (VN-2000)と推定")
                        gdf_assumed = gdf.set_crs(epsg=HANOI_VN2000_EPSG, allow_override=True)
                        gdf_wgs84 = gdf_assumed.to_crs(epsg=WGS84_EPSG)
                        bounds_wgs84 = gdf_wgs84.total_bounds
                        print("  空間範囲（WGS84・推定）:")
                        print(f"    経度: {bounds_wgs84[0]:.6f} ～ {bounds_wgs84[2]:.6f}")
                        print(f"    緯度: {bounds_wgs84[1]:.6f} ～ {bounds_wgs84[3]:.6f}")
                        crs_assumed = HANOI_VN2000_CRS
                    except Exception as e:  # noqa: BLE001 - 変換に失敗しても残りの情報は記録する
                        logger.warning("%s のWGS84変換に失敗しました: %s", gpkg_file.name, e)

            # 結果保存
            gis_results[suffix] = {
                "file": gpkg_file.name,
                "file_size_mb": round(file_size_mb, 2),
                "crs": crs_str,
                "crs_epsg": crs_epsg,
                "crs_assumed": crs_assumed,
                "feature_count": len(gdf),
                "geometry_types": geom_types.to_dict(),
                "bounds": {
                    "minx": float(bounds[0]),
                    "miny": float(bounds[1]),
                    "maxx": float(bounds[2]),
                    "maxy": float(bounds[3]),
                },
            }

            if bounds_wgs84 is not None:
                gis_results[suffix]["bounds_wgs84"] = {
                    "lon_min": float(bounds_wgs84[0]),
                    "lat_min": float(bounds_wgs84[1]),
                    "lon_max": float(bounds_wgs84[2]),
                    "lat_max": float(bounds_wgs84[3]),
                }

        except Exception as e:  # noqa: BLE001 - 1ファイルの失敗で全体を止めない
            logger.error("%s の分析に失敗しました: %s", gpkg_file.name, e)
            gis_results[suffix] = {"error": str(e)}

    return gis_results


def analyze_lst_data() -> dict[str, Any]:
    """LSTデータの分析"""
    print("\n" + "=" * 80)
    print("LSTデータ分析")
    print("=" * 80)

    lst_results = {}

    # 1. 設定ファイル
    config_path = Path("data/input/gee_calc_LST_info.csv")
    if config_path.exists():
        df_config = pd.read_csv(config_path, encoding="utf-8")
        print(f"\n設定ファイル: {config_path}")
        print(f"設定数: {len(df_config)}")
        for idx, row in df_config.iterrows():
            print(f"\n  設定 {idx + 1}:")
            print(f"    ROI: {row['roi_shapefile_path']}")
            print(f"    期間: {row['start_date']} ～ {row['end_date']}")
            print(f"    出力EPSG: {row['output_epsg']}")
            print(f"    手法: {row['lst_method']}")

        lst_results["config"] = df_config.to_dict("records")

    # 2. 結果ファイル
    results_path = Path("data/output/gee_calc_LST_results.csv")
    if results_path.exists():
        df_results = pd.read_csv(results_path, encoding="utf-8")
        print(f"\n結果ファイル: {results_path}")
        print(f"レコード数: {len(df_results)}")
        print(f"期間: {df_results['date'].min()} ～ {df_results['date'].max()}")

        exported = df_results[df_results["exported"]]
        print(f"エクスポート済み: {len(exported)}/{len(df_results)}")

        valid = df_results[df_results["valid_pixel_ratio"] > 50]
        if len(valid) > 0:
            print(f"\n有効データ（有効ピクセル>50%）: {len(valid)}件")
            print(f"  平均LST: {valid['mean_temp_c'].mean():.2f}°C")
            print(
                f"  LST範囲: {valid['min_temp_c'].min():.2f} ～ {valid['max_temp_c'].max():.2f}°C"
            )

        lst_results["results_summary"] = {
            "record_count": len(df_results),
            "exported_count": len(exported),
            "valid_count": len(valid),
        }

    # 3. ROIファイル
    roi_dir = Path("data/gis/boundaries")
    if roi_dir.exists():
        roi_files = list(roi_dir.rglob("*.shp")) + list(roi_dir.rglob("*.gpkg"))
        print(f"\nROIファイル: {len(roi_files)}件")

        roi_info = {}
        for roi_file in roi_files:
            try:
                gdf = gpd.read_file(roi_file)
                bounds_wgs84 = gdf.to_crs(epsg=WGS84_EPSG).total_bounds

                print(f"\n  {roi_file.name}:")
                print(f"    CRS: EPSG:{gdf.crs.to_epsg()}")
                print(
                    f"    範囲（WGS84）: 経度 {bounds_wgs84[0]:.4f}～{bounds_wgs84[2]:.4f}, "
                    f"緯度 {bounds_wgs84[1]:.4f}～{bounds_wgs84[3]:.4f}"
                )

                roi_info[roi_file.stem] = {
                    "file": roi_file.name,
                    "crs_epsg": gdf.crs.to_epsg(),
                    "bounds_wgs84": {
                        "lon_min": float(bounds_wgs84[0]),
                        "lat_min": float(bounds_wgs84[1]),
                        "lon_max": float(bounds_wgs84[2]),
                        "lat_max": float(bounds_wgs84[3]),
                    },
                }
            except Exception as e:  # noqa: BLE001 - 1ファイルの失敗で全体を止めない
                logger.error("%s の読み込みに失敗しました: %s", roi_file.name, e)

        lst_results["roi"] = roi_info

    return lst_results


def main() -> None:
    """メイン処理"""
    configure_logging()
    # 読み込むデータに由来する警告を、この分析の間だけ表示しない
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        print("データ整備状況分析")
        print()

        # GISデータ分析
        gis_results = analyze_gis_data()

        # LSTデータ分析
        lst_results = analyze_lst_data()

        # 結果を保存
        output_file = Path("data/output/data_preparation_analysis.json")
        output_file.parent.mkdir(parents=True, exist_ok=True)

        combined = {"gis_data": gis_results, "lst_data": lst_results}

        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(combined, f, ensure_ascii=False, indent=2)

        print(f"\n{'=' * 80}")
        print(f"分析完了！結果を {output_file} に保存しました")
        print("=" * 80)


if __name__ == "__main__":
    main()
