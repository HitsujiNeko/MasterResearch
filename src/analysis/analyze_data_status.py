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
import numpy as np
import pandas as pd

from src.common.config import HANOI_VN2000_CRS, HANOI_VN2000_EPSG, PROJECT_ROOT, WGS84_EPSG
from src.common.log_setup import configure_logging
from src.common.paths import to_project_relative_string

logger = logging.getLogger(__name__)

# 分析する測量 GIS（merge_*.gpkg）の種類
SUFFIXES = ["CS", "DC", "DH", "GT", "RG", "TH", "TV"]


def read_gis_file(gpkg_file: Path) -> gpd.GeoDataFrame:
    """統合した GeoPackage を読み込む。文字コードで失敗する場合は別の読み方を試す。

    Args:
        gpkg_file: 読み込む GeoPackage。
    Returns:
        読み込んだ地物。
    """
    # データ読込（geometryのみ、テキスト属性はスキップ）
    try:
        return gpd.read_file(str(gpkg_file), encoding="utf-8", ignore_geometry=False)
    except UnicodeDecodeError:
        # エンコーディングエラー時は、latin1で試行
        try:
            return gpd.read_file(str(gpkg_file), encoding="latin1")
        except Exception as e:  # noqa: BLE001 - 失敗の型を問わず fiona の直接読込を試す
            logger.warning(
                "%s の latin1 での読込にも失敗（%s）。fionaで直接読込を試行します。",
                gpkg_file.name,
                e,
            )
            # 最終手段：fionaで直接読み込み、geometryのみ取得
            import fiona

            with fiona.open(str(gpkg_file)) as src:
                features = list(src)
            return gpd.GeoDataFrame.from_features(features)


def convert_bounds_to_wgs84(
    gdf: gpd.GeoDataFrame, file_name: str
) -> tuple[np.ndarray | None, str | None]:
    """地物の空間範囲を WGS84 に変換する。EPSG コードを取れなければ座標の範囲から推定する。

    Args:
        gdf: 対象の地物。
        file_name: 警告に出すファイル名。
    Returns:
        (WGS84 の範囲 [経度の最小, 緯度の最小, 経度の最大, 緯度の最大], 推定した CRS)。
        元が WGS84 の場合と、変換しない・できない場合の範囲は None。
        CRS を推定していなければ 2 つ目は None。
    """
    crs_epsg = gdf.crs.to_epsg() if gdf.crs else None
    if crs_epsg:
        if crs_epsg == WGS84_EPSG:
            return None, None
        try:
            return gdf.to_crs(epsg=WGS84_EPSG).total_bounds, None
        except Exception as e:  # noqa: BLE001 - 変換に失敗しても残りの情報は記録する
            logger.warning("%s のWGS84変換に失敗しました: %s", file_name, e)
            return None, None

    # CRS未定義の場合、座標範囲からVN-2000 (EPSG:5897)と推定して変換
    min_x, min_y = gdf.total_bounds[:2]
    if not (400000 < min_x < 800000 and 1500000 < min_y < 2500000):
        return None, None
    try:
        gdf_assumed = gdf.set_crs(epsg=HANOI_VN2000_EPSG, allow_override=True)
        return gdf_assumed.to_crs(epsg=WGS84_EPSG).total_bounds, HANOI_VN2000_CRS
    except Exception as e:  # noqa: BLE001 - 変換に失敗しても残りの情報は記録する
        logger.warning("%s のWGS84変換に失敗しました: %s", file_name, e)
        return None, None


def summarize_gis_layer(
    gdf: gpd.GeoDataFrame, file_name: str, file_size_mb: float
) -> dict[str, Any]:
    """1 ファイル分の CRS・地物数・ジオメトリの種類・空間範囲を集計する。

    Args:
        gdf: 読み込んだ地物。
        file_name: ファイル名。
        file_size_mb: ファイルサイズ（MB）。
    Returns:
        JSON に書き出す 1 ファイル分の記録。WGS84 の範囲が無い場合は
        `bounds_wgs84` のキーを持たない。
    """
    crs_str = str(gdf.crs) if gdf.crs else "未定義"
    crs_epsg = gdf.crs.to_epsg() if gdf.crs else None
    geom_types = gdf.geometry.geom_type.value_counts()
    bounds = gdf.total_bounds
    bounds_wgs84, crs_assumed = convert_bounds_to_wgs84(gdf, file_name)

    summary: dict[str, Any] = {
        "file": file_name,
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
        summary["bounds_wgs84"] = {
            "lon_min": float(bounds_wgs84[0]),
            "lat_min": float(bounds_wgs84[1]),
            "lon_max": float(bounds_wgs84[2]),
            "lat_max": float(bounds_wgs84[3]),
        }

    return summary


def print_gis_summary(summary: dict[str, Any]) -> None:
    """1 ファイル分の集計結果を標準出力に表示する。

    Args:
        summary: `summarize_gis_layer` の戻り値。
    """
    print(f"  CRS: {summary['crs'][:60]}")
    if summary["crs_epsg"]:
        print(f"  EPSG: {summary['crs_epsg']}")
    else:
        print("  EPSG: 未定義（ローカル座標系の可能性）")

    print(f"  地物数: {summary['feature_count']:,}")

    print("  ジオメトリタイプ:")
    for geom_type, count in summary["geometry_types"].items():
        print(f"    - {geom_type}: {count:,}")

    bounds = summary["bounds"]
    print("  空間範囲（投影座標）:")
    print(f"    X: {bounds['minx']:.2f} ～ {bounds['maxx']:.2f}")
    print(f"    Y: {bounds['miny']:.2f} ～ {bounds['maxy']:.2f}")

    wgs84 = summary.get("bounds_wgs84")
    if wgs84 is None:
        return
    if summary["crs_assumed"]:
        print("  → 座標範囲からEPSG:5897 (VN-2000)と推定")
        print("  空間範囲（WGS84・推定）:")
    else:
        print("  空間範囲（WGS84）:")
    print(f"    経度: {wgs84['lon_min']:.6f} ～ {wgs84['lon_max']:.6f}")
    print(f"    緯度: {wgs84['lat_min']:.6f} ～ {wgs84['lat_max']:.6f}")


def strip_project_root(message: str) -> str:
    """エラーの文面から、プロジェクトルートの絶対パスの部分を取り除く。

    結果の JSON は Git 管理下に書き出すため、実行した人のフォルダ名を残さない。
    区切りが `\\`・`/`・エスケープした `\\\\` のどれで書かれていても取り除く。

    Args:
        message: エラーの文面。
    Returns:
        プロジェクトルート以下がプロジェクト相対の表記になった文面。
    """
    root = str(PROJECT_ROOT)
    for prefix in (root.replace("\\", "\\\\"), root, PROJECT_ROOT.as_posix()):
        for separator in ("\\\\", "\\", "/"):
            message = message.replace(prefix + separator, "")
    return message


def analyze_gis_data() -> dict[str, Any]:
    """GISデータ（gpkg）の分析"""
    merge_dir = PROJECT_ROOT / "整備データ" / "merge"

    print("=" * 80)
    print("GISデータ分析")
    print("=" * 80)

    gis_results = {}

    for suffix in SUFFIXES:
        gpkg_file = merge_dir / f"merge_{suffix}.gpkg"
        if not gpkg_file.exists():
            continue

        print(f"\n【{suffix}】 {gpkg_file.name}")

        try:
            file_size_mb = gpkg_file.stat().st_size / (1024 * 1024)
            print(f"  サイズ: {file_size_mb:.2f} MB")

            summary = summarize_gis_layer(read_gis_file(gpkg_file), gpkg_file.name, file_size_mb)
            print_gis_summary(summary)
            gis_results[suffix] = summary

        except Exception as e:  # noqa: BLE001 - 1ファイルの失敗で全体を止めない
            logger.error("%s の分析に失敗しました: %s", gpkg_file.name, e)
            gis_results[suffix] = {"error": strip_project_root(str(e))}

    return gis_results


def analyze_lst_config() -> list[dict[str, Any]] | None:
    """LST 算出の設定ファイルを読み、設定の一覧を返す。

    Returns:
        設定の一覧。設定ファイルが無ければ None。
    """
    config_path = PROJECT_ROOT / "data" / "input" / "gee_calc_LST_info.csv"
    if not config_path.exists():
        return None

    df_config = pd.read_csv(config_path, encoding="utf-8")
    print(f"\n設定ファイル: {to_project_relative_string(config_path, project_root=PROJECT_ROOT)}")
    print(f"設定数: {len(df_config)}")
    for idx, row in df_config.iterrows():
        print(f"\n  設定 {idx + 1}:")
        print(f"    ROI: {row['roi_shapefile_path']}")
        print(f"    期間: {row['start_date']} ～ {row['end_date']}")
        print(f"    出力EPSG: {row['output_epsg']}")
        print(f"    手法: {row['lst_method']}")

    return df_config.to_dict("records")


def analyze_lst_results() -> dict[str, int] | None:
    """LST 算出の結果ファイルを読み、件数をまとめる。

    Returns:
        全件・出力済み・有効（有効画素が 50% 超）の件数。結果ファイルが無ければ None。
    """
    results_path = PROJECT_ROOT / "data" / "output" / "gee_calc_LST_results.csv"
    if not results_path.exists():
        return None

    df_results = pd.read_csv(results_path, encoding="utf-8")
    print(f"\n結果ファイル: {to_project_relative_string(results_path, project_root=PROJECT_ROOT)}")
    print(f"レコード数: {len(df_results)}")
    print(f"期間: {df_results['date'].min()} ～ {df_results['date'].max()}")

    exported = df_results[df_results["exported"]]
    print(f"エクスポート済み: {len(exported)}/{len(df_results)}")

    valid = df_results[df_results["valid_pixel_ratio"] > 50]
    if len(valid) > 0:
        print(f"\n有効データ（有効ピクセル>50%）: {len(valid)}件")
        print(f"  平均LST: {valid['mean_temp_c'].mean():.2f}°C")
        print(f"  LST範囲: {valid['min_temp_c'].min():.2f} ～ {valid['max_temp_c'].max():.2f}°C")

    return {
        "record_count": len(df_results),
        "exported_count": len(exported),
        "valid_count": len(valid),
    }


def analyze_roi_files() -> dict[str, Any] | None:
    """ROI（境界データ）の CRS と WGS84 の範囲をまとめる。

    Returns:
        ファイル名（拡張子なし）をキーにした記録。ROI のディレクトリが無ければ None。
    """
    roi_dir = PROJECT_ROOT / "data" / "gis" / "boundaries"
    if not roi_dir.exists():
        return None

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

    return roi_info


def analyze_lst_data() -> dict[str, Any]:
    """LSTデータの分析（設定・結果・ROI）"""
    print("\n" + "=" * 80)
    print("LSTデータ分析")
    print("=" * 80)

    sections = {
        "config": analyze_lst_config(),
        "results_summary": analyze_lst_results(),
        "roi": analyze_roi_files(),
    }
    # 入力が無かった項目はキーごと出力しない
    return {key: value for key, value in sections.items() if value is not None}


def main(argv: list[str] | None = None) -> None:
    """メイン処理

    Args:
        argv: 使わない。このスクリプトは引数を持たず、main の形を雛形にそろえるために受け取る。
    """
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
        output_file = PROJECT_ROOT / "data" / "output" / "data_preparation_analysis.json"
        output_file.parent.mkdir(parents=True, exist_ok=True)

        combined = {"gis_data": gis_results, "lst_data": lst_results}

        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(combined, f, ensure_ascii=False, indent=2)

        print(f"\n{'=' * 80}")
        saved_to = to_project_relative_string(output_file, project_root=PROJECT_ROOT)
        print(f"分析完了！結果を {saved_to} に保存しました")
        print("=" * 80)


if __name__ == "__main__":
    main()
