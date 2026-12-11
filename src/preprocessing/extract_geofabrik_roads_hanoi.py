"""
Geofabrik Vietnam extract から Hanoi ROI の道路ラインを抽出する。

本スクリプトは Geofabrik の `.osm.pbf` を QGIS 同梱の `ogr2ogr` で読み込み、
`lines` レイヤのうち `highway` 属性を持つ道路ラインだけを抽出する。
抽出結果は Hanoi ROI でクリップし、GeoPackage とサマリー JSON に保存する。
"""

from __future__ import annotations

import argparse
import logging
import subprocess
from pathlib import Path
from typing import Any

from src.common.config import DEFAULT_HANOI_ROI_PATH, DEFAULT_OPEN_GIS_OUTPUT_DIR, PROJECT_ROOT
from src.common.gdal_tools import find_gdal_toolset
from src.common.geopackage import remove_geopackage, replace_geopackage
from src.common.log_setup import configure_logging
from src.common.paths import to_project_relative_string
from src.common.roi import load_roi_geometry
from src.common.staged_output import replace_file, staging_path
from src.common.summary import save_summary

DEFAULT_INPUT_PBF = PROJECT_ROOT / "data" / "gis" / "raw" / "vietnam-260408.osm.pbf"
DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "data" / "gis" / "roads" / "hanoi_osm_roads.gpkg"
DEFAULT_SUMMARY_PATH = DEFAULT_OPEN_GIS_OUTPUT_DIR / "hanoi_osm_roads_summary.json"
DEFAULT_LAYER_NAME = "roads"
REQUEST_TIMEOUT_SECONDS = 3600


logger = logging.getLogger(__name__)


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解析する。

    Args:
        argv: 引数のリスト。None のときはコマンドラインの引数を使う。
    """
    parser = argparse.ArgumentParser(
        description="Geofabrik Vietnam extract から Hanoi ROI の道路ラインを抽出する。"
    )
    parser.add_argument(
        "--input-pbf",
        type=Path,
        default=DEFAULT_INPUT_PBF,
        help="入力 OSM PBF パス。",
    )
    parser.add_argument(
        "--roi-path",
        type=Path,
        default=DEFAULT_HANOI_ROI_PATH,
        help="ROI の Shapefile パス。",
    )
    parser.add_argument(
        "--output-path",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="出力 GeoPackage パス。",
    )
    parser.add_argument(
        "--summary-path",
        type=Path,
        default=DEFAULT_SUMMARY_PATH,
        help="出力サマリー JSON パス。",
    )
    parser.add_argument(
        "--layer-name",
        default=DEFAULT_LAYER_NAME,
        help="GeoPackage に保存するレイヤ名。",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="既存の出力ファイルを上書きする。",
    )
    return parser.parse_args(argv)


def ensure_input_files(input_pbf: Path, roi_path: Path) -> None:
    """入力ファイルの存在を検証する。"""
    if not input_pbf.exists():
        raise FileNotFoundError(f"入力 OSM PBF が見つかりません: {input_pbf}")
    if not roi_path.exists():
        raise FileNotFoundError(f"ROI ファイルが見つかりません: {roi_path}")


def build_gdal_environment(gdal_data_path: Path) -> dict[str, str]:
    """OSM ドライバが動く GDAL 環境変数を構築する。"""
    environment = dict(**subprocess.os.environ)
    environment["GDAL_DATA"] = str(gdal_data_path)
    return environment


def check_existing_output(output_path: Path, overwrite: bool) -> None:
    """既存の出力を置き換えてよいかを検査する。

    既存の出力はここでは削除しない。新しい出力は一時ファイルに書き、抽出・件数の取得・
    サマリーの保存がすべて成功してから置き換えるため、途中で失敗しても既存の出力が残る。

    Args:
        output_path: 出力 GeoPackage のパス。
        overwrite: 既存の出力を置き換えてよいか。

    Raises:
        FileExistsError: 出力が既に存在し、``overwrite`` が偽の場合。
    """
    if output_path.exists() and not overwrite:
        raise FileExistsError(
            f"出力ファイルは既に存在します: {output_path}。"
            "上書きする場合は --overwrite を指定してください。"
        )


def discard_staged_outputs(temp_output_path: Path, temp_summary_path: Path) -> None:
    """書きかけ・前回の残りの一時 GeoPackage・一時サマリーを削除する。

    Args:
        temp_output_path: 一時 GeoPackage のパス（SQLite の付随ファイルも消す）。
        temp_summary_path: 一時サマリー JSON のパス。
    """
    remove_geopackage(temp_output_path)
    temp_summary_path.unlink(missing_ok=True)


def commit_staged_outputs(
    temp_output_path: Path,
    output_path: Path,
    temp_summary_path: Path,
    summary_path: Path,
) -> None:
    """書き出し済みの一時 GeoPackage・サマリー JSON で出力を置き換える。

    GeoPackage を先に置き換える。Windows で置き換えが失敗する主な原因は QGIS などが
    GeoPackage を開いていることで、先に置き換えておけば、そこで失敗しても GeoPackage と
    サマリーの両方が古いまま残る。失敗したときは、抽出し直さずに回収できるよう
    一時 GeoPackage を残し、一時サマリーは消す（サマリーの置き場は git の追跡対象のため）。

    Args:
        temp_output_path: 書き出し済みの一時 GeoPackage のパス。
        output_path: 出力 GeoPackage のパス。
        temp_summary_path: 書き出し済みの一時サマリー JSON のパス。
        summary_path: サマリー JSON のパス。

    Raises:
        OSError: 置き換えに失敗した場合。
    """
    try:
        replace_geopackage(temp_output_path, output_path)
    except OSError:
        temp_summary_path.unlink(missing_ok=True)
        raise
    replace_file(temp_summary_path, summary_path)


def build_extract_command(
    ogr2ogr_path: Path,
    input_pbf: Path,
    roi_path: Path,
    output_path: Path,
    layer_name: str,
) -> list[str]:
    """道路抽出用の ogr2ogr コマンドを構築する。"""
    return [
        str(ogr2ogr_path),
        "-progress",
        "-skipfailures",
        "-f",
        "GPKG",
        str(output_path),
        str(input_pbf),
        "lines",
        "-where",
        "highway IS NOT NULL",
        "-select",
        "osm_id,name,highway,z_order,other_tags",
        "-clipsrc",
        str(roi_path),
        "-nlt",
        "MULTILINESTRING",
        "-nln",
        layer_name,
        "-lco",
        "SPATIAL_INDEX=YES",
        "-makevalid",
    ]


def run_extract_command(command: list[str], environment: dict[str, str]) -> None:
    """道路抽出コマンドを実行する。"""
    logger.info("道路抽出を開始します。")
    subprocess.run(
        command,
        check=True,
        timeout=REQUEST_TIMEOUT_SECONDS,
        env=environment,
    )


def extract_feature_count(
    ogrinfo_path: Path, output_path: Path, layer_name: str, environment: dict[str, str]
) -> int:
    """出力 GeoPackage の件数を取得する。"""
    command = [str(ogrinfo_path), "-so", "-al", str(output_path), layer_name]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        # GDAL はパス・メッセージを UTF-8 で出力する。属性値は元のバイト列のまま出ることがあり、
        # Windows が返すエラー文は cp932 で混ざることもあるため、読めない文字は置き換える
        # （ここで使うのは件数の行だけ）
        encoding="utf-8",
        errors="replace",
        check=True,
        timeout=120,
        env=environment,
    )
    for line in result.stdout.splitlines():
        if "Feature Count:" not in line:
            continue
        return int(line.split(":")[-1].strip())
    raise ValueError(f"Feature Count を取得できませんでした: {output_path}")


def build_summary(
    input_pbf: Path,
    roi_path: Path,
    output_path: Path,
    summary_path: Path,
    layer_name: str,
    feature_count: int,
    measured_path: Path | None = None,
) -> dict[str, Any]:
    """出力サマリーを組み立てる。

    Args:
        input_pbf: 入力 OSM PBF のパス。
        roi_path: ROI のパス。
        output_path: サマリーに記録する出力 GeoPackage のパス（最終の出力先）。
        summary_path: サマリー JSON のパス。
        layer_name: レイヤ名。
        feature_count: 地物数。
        measured_path: ファイルサイズを測るパス。一時ファイルに書いた段階で組み立てる
            場合に渡す。``None`` なら ``output_path`` を測る。

    Returns:
        サマリー辞書。
    """
    file_size_mb = round((measured_path or output_path).stat().st_size / (1024 * 1024), 2)
    return {
        "input_pbf": to_project_relative_string(input_pbf, project_root=PROJECT_ROOT),
        "roi_path": to_project_relative_string(roi_path, project_root=PROJECT_ROOT),
        "output_path": to_project_relative_string(output_path, project_root=PROJECT_ROOT),
        "summary_path": to_project_relative_string(summary_path, project_root=PROJECT_ROOT),
        "layer_name": layer_name,
        "feature_count": feature_count,
        "file_size_mb": file_size_mb,
    }


def run(
    input_pbf: Path,
    roi_path: Path,
    output_path: Path,
    summary_path: Path,
    layer_name: str,
    overwrite: bool,
) -> None:
    """道路抽出処理を実行する。"""
    ensure_input_files(input_pbf, roi_path)
    # ROI が壊れているときは、時間のかかる抽出に進む前に止める。クリップは ogr2ogr の
    # -clipsrc に ROI のパスを渡して行うため、読み込んだジオメトリは使わない
    load_roi_geometry(roi_path)
    ogr2ogr_path, ogrinfo_path, gdal_data_path = find_gdal_toolset()
    environment = build_gdal_environment(gdal_data_path)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    check_existing_output(output_path, overwrite)

    # 新しい出力は出力先と同じディレクトリの一時ファイルに書き、すべて成功してから
    # 置き換える。前回の中断で残った一時ファイルは先に片付ける（ogr2ogr が既存の
    # GeoPackage に追記しないようにするため）
    temp_output_path = staging_path(output_path)
    temp_summary_path = staging_path(summary_path)
    discard_staged_outputs(temp_output_path, temp_summary_path)
    try:
        command = build_extract_command(
            ogr2ogr_path=ogr2ogr_path,
            input_pbf=input_pbf,
            roi_path=roi_path,
            output_path=temp_output_path,
            layer_name=layer_name,
        )
        run_extract_command(command, environment)
        feature_count = extract_feature_count(
            ogrinfo_path, temp_output_path, layer_name, environment
        )
        summary = build_summary(
            input_pbf=input_pbf,
            roi_path=roi_path,
            output_path=output_path,
            summary_path=summary_path,
            layer_name=layer_name,
            feature_count=feature_count,
            measured_path=temp_output_path,
        )
        save_summary(summary, temp_summary_path)
    except BaseException:
        # 既存の出力には触れていないので、書きかけの一時ファイルだけを消す
        discard_staged_outputs(temp_output_path, temp_summary_path)
        raise

    commit_staged_outputs(
        temp_output_path=temp_output_path,
        output_path=output_path,
        temp_summary_path=temp_summary_path,
        summary_path=summary_path,
    )

    logger.info("抽出が完了しました。")
    logger.info("地物数: %s", feature_count)
    logger.info("GeoPackage の出力先: %s", output_path)
    logger.info("サマリー JSON の出力先: %s", summary_path)


def main(argv: list[str] | None = None) -> None:
    """エントリーポイント。

    Args:
        argv: コマンドライン引数のリスト。None のときはコマンドラインの引数を使う。
    """
    configure_logging()
    args = parse_arguments(argv)
    run(
        input_pbf=args.input_pbf,
        roi_path=args.roi_path,
        output_path=args.output_path,
        summary_path=args.summary_path,
        layer_name=args.layer_name,
        overwrite=args.overwrite,
    )


if __name__ == "__main__":
    main()
