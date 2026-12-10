"""修士論文 4.1 節の、主採用の観測の LST の分布図を描くヘッドレス PyQGIS のランナー。

**QGIS 同梱の Python 専用**（conda 環境の Python には ``qgis.core`` が無い）。作図は
:mod:`src.visualization.qgis_figure` の ``build_gis_figure`` に任せ、本スクリプトは
レイヤの読み込みと呼び出しだけを行う（手順の正本は
``docs/02_methods/qgis_figure_generation.md`` の「図の生成手段」）。

都心部（測量 GIS の有効域）の範囲は EPSG:5897 で保存されている。OSGeo4W 同梱の proj.db が
古く、QGIS で EPSG:5897 から EPSG:4326 へ再投影すると失敗またはずれるおそれがあるため、
都心部の範囲は conda 環境で EPSG:4326 に変換したファイルを ``--survey-extent`` に渡す。

QGIS 同梱の Python は ``PYTHONPATH`` を空にするため、リポジトリのルートで ``-m`` を付けて
実行する（``-m`` によりカレントディレクトリが import の探索先に入り、``src`` を import できる）。

実行例（PowerShell。リポジトリのルートで実行する。<repo_root> はリポジトリのルート）::

    & "C:\\OSGeo4W\\bin\\python-qgis-ltr.bat" -m scripts.make_thesis_lst_map <repo_root> \\
        --survey-extent <EPSG:4326 の都心部の範囲>
"""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Mapping
from pathlib import Path

from src.common.config import PRIMARY_OBSERVATION_ID, WGS84_CRS
from src.common.log_setup import configure_logging

logger = logging.getLogger(__name__)

# 論文での主採用の観測の日付の表記
OBSERVATION_LABEL = "2022-09-06"
LST_RELATIVE_PATH = (
    Path("data") / "satellite" / "lst" / "2022" / f"LST_Landsat8_{PRIMARY_OBSERVATION_ID}Z.tif"
)
ROI_RELATIVE_PATH = Path("data") / "gis" / "boundaries" / "hanoi" / "hanoi_ROI_EPSG4326.shp"
STYLE_RELATIVE_PATH = Path("qgis") / "styles" / "lst_colorramp.qml"
OUTPUT_RELATIVE_PATH = (
    Path("images") / "results" / f"lst_landsat8_hanoi_{PRIMARY_OBSERVATION_ID}.png"
)
SURVEY_LAYER_NAME = "都心部（測量 GIS の有効域）"
# 都心部の範囲の線の色（LST の色の段階と紛れない黒）と太さ（mm）
SURVEY_OUTLINE_COLOR = "0,0,0,255"
SURVEY_OUTLINE_WIDTH = "0.5"


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解析する。

    Args:
        argv: 引数のリスト（スクリプト名を除く）。``None`` ならコマンドラインの引数を使う。
    Returns:
        解析済み引数。
    """
    parser = argparse.ArgumentParser(description="主採用の観測の LST の分布図を描く。")
    parser.add_argument("repo_root", type=Path, help="リポジトリ（worktree）のルート")
    parser.add_argument(
        "--survey-extent",
        type=Path,
        required=True,
        help="EPSG:4326 に変換した都心部の範囲（ベクタ。相対パスはリポジトリのルート基準）",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="出力先（既定は images/results/。相対パスはリポジトリのルート基準）",
    )
    return parser.parse_args(argv)


def set_wgs84_crs(layer: object, crs_class: type) -> None:
    """WGS84 の経緯度のレイヤに、EPSG:4326 を明示して設定する。

    geopandas で書いた GeoPackage は、QGIS では EPSG の番号なし（authid が空）の座標系として
    読まれることがある。その場合に、経緯度・WGS84 であることを PROJ 文字列で確かめてから
    EPSG:4326 を設定する（別の座標系のファイルを渡した取り違えは止める）。

    Args:
        layer: 対象の ``QgsVectorLayer``。
        crs_class: ``QgsCoordinateReferenceSystem``。qgis.core は関数内で import するため
            引数で受け取る。
    Returns:
        None
    Raises:
        ValueError: レイヤの座標系が WGS84 の経緯度でない場合。
    """
    crs = layer.crs()
    if crs.authid() == WGS84_CRS:
        return
    proj = crs.toProj()
    if not ("+proj=longlat" in proj and "+datum=WGS84" in proj):
        raise ValueError(f"都心部の範囲は EPSG:4326 に変換して渡してください: {proj}")
    layer.setCrs(crs_class(WGS84_CRS))


def resolve_from_root(path: Path, repo_root: Path) -> Path:
    """パスを解決する（相対パスは実行時のカレントディレクトリではなくリポジトリのルート基準）。

    Args:
        path: 引数で指定されたパス。
        repo_root: リポジトリのルート。
    Returns:
        絶対パス。
    """
    return path if path.is_absolute() else repo_root / path


def resolve_output(output: Path | None, repo_root: Path) -> Path:
    """出力先を決める。

    Args:
        output: 引数で指定された出力先。``None`` なら既定（``images/results/``）。
        repo_root: リポジトリのルート。
    Returns:
        出力先の絶対パス。
    """
    return resolve_from_root(OUTPUT_RELATIVE_PATH if output is None else output, repo_root)


def qgis_prefix_path(environ: Mapping[str, str]) -> str:
    """QGIS の接頭辞パスを環境変数から取る。

    Args:
        environ: 環境変数。
    Returns:
        ``QGIS_PREFIX_PATH`` の値。
    Raises:
        RuntimeError: 環境変数が無い場合（QGIS 同梱の Python 以外で実行したとき）。
    """
    if "QGIS_PREFIX_PATH" not in environ:
        raise RuntimeError(
            "環境変数 QGIS_PREFIX_PATH がありません。"
            "QGIS 同梱の Python（python-qgis-ltr.bat）で実行してください"
        )
    return environ["QGIS_PREFIX_PATH"]


def main(argv: list[str] | None = None) -> int:
    """LST・ROI・都心部の範囲を読み込み、分布図を出力する。

    Args:
        argv: 引数のリスト（スクリプト名を除く）。``None`` ならコマンドラインの引数を使う。
    Returns:
        終了コード（成功で 0）。
    Raises:
        ValueError: レイヤを読み込めない場合、都心部の範囲が EPSG:4326 でない場合。
        RuntimeError: 図の書き出しに失敗した場合。
    """
    configure_logging()
    args = parse_arguments(argv)
    repo_root = args.repo_root.resolve()
    # QGIS 同梱の Python 以外で実行したときに案内を出すため、qgis.core の import より先に確かめる
    prefix_path = qgis_prefix_path(os.environ)

    from qgis.core import (
        QgsApplication,
        QgsCoordinateReferenceSystem,
        QgsFillSymbol,
        QgsProject,
        QgsRasterLayer,
        QgsVectorLayer,
    )

    QgsApplication.setPrefixPath(prefix_path, True)
    app = QgsApplication([], False)
    app.initQgis()
    try:
        from src.visualization import figure_layout as fl
        from src.visualization import qgis_figure as qf

        # worktree で作業中に本体の src を読んでいないかを確かめられるよう、場所を記録する
        logger.info("読み込んだ図モジュール: %s", qf.__file__)
        project = QgsProject.instance()
        lst = QgsRasterLayer(str(repo_root / LST_RELATIVE_PATH), "LST")
        roi = QgsVectorLayer(str(repo_root / ROI_RELATIVE_PATH), "ROI", "ogr")
        survey_path = resolve_from_root(args.survey_extent, repo_root)
        survey = QgsVectorLayer(str(survey_path), SURVEY_LAYER_NAME, "ogr")
        # パスの誤りなどで無効なレイヤを渡すと原因の分かりにくい失敗になるため、先に止める
        invalid = [layer.name() for layer in (lst, roi, survey) if not layer.isValid()]
        if invalid:
            raise ValueError(f"レイヤを読み込めません: {invalid}")
        set_wgs84_crs(survey, QgsCoordinateReferenceSystem)
        project.addMapLayers([lst, roi, survey])
        message, ok = lst.loadNamedStyle(str(repo_root / STYLE_RELATIVE_PATH))
        if not ok:
            raise ValueError(f"LST のスタイルを読み込めません: {message}")
        qf.style_roi_outline(roi)
        survey.renderer().setSymbol(
            QgsFillSymbol.createSimple(
                {
                    "color": "0,0,0,0",
                    "outline_color": SURVEY_OUTLINE_COLOR,
                    "outline_width": SURVEY_OUTLINE_WIDTH,
                }
            )
        )
        qf.set_raster_itemized_legend(lst)
        output = resolve_output(args.output, repo_root)
        output.parent.mkdir(parents=True, exist_ok=True)
        result = qf.build_gis_figure(
            "LST",
            "ROI",
            f"Landsat 8 LST {OBSERVATION_LABEL} － Hanoi ROI",
            str(output),
            legend_kind=fl.LEGEND_ITEMS,
            overlay_layer_names=[SURVEY_LAYER_NAME],
        )
        if not result.get("ok"):
            raise RuntimeError(f"図の書き出しに失敗しました: {result}")
        print(f"図を書き出しました: {output}")
    finally:
        app.exitQgis()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
