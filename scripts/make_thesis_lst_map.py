"""修士論文の LST の分布図を描くヘッドレス PyQGIS のランナー。

4.1 節の主採用の観測の図と、付録の比較用の観測の図を描く。

**QGIS 同梱の Python 専用**（conda 環境の Python には ``qgis.core`` が無い）。作図は
:mod:`src.visualization.qgis_figure` の ``build_gis_figure`` に任せ、本スクリプトは
レイヤの読み込みと呼び出しだけを行う（手順の正本は
``docs/02_methods/qgis_figure_generation.md`` の「図の生成手段」）。

都心部（測量 GIS の有効域）の範囲は EPSG:5897 で保存されている。OSGeo4W 同梱の proj.db が
古く、QGIS で EPSG:5897 から EPSG:4326 へ再投影すると失敗またはずれるおそれがあるため、
都心部の範囲は conda 環境で EPSG:4326 に変換したファイルを ``--survey-extent`` に渡す。

観測は ``--observation`` で選ぶ（既定は主採用の観測）。色の段階は ``qgis/styles/lst_colorramp.qml``
（20〜50 °C）による。``--stretch`` を付けると、同じ配色のまま、GeoTIFF の有効画素（ROI の外の
画素も含む）の LST の平均を中心に、標準偏差に合わせた幅へ割り当て直す（乾季の観測など、
分布が 20〜50 °C の一部に偏る観測用）。

QGIS 同梱の Python は ``PYTHONPATH`` を空にするため、リポジトリのルートで ``-m`` を付けて
実行する（``-m`` によりカレントディレクトリが import の探索先に入り、``src`` を import できる）。

実行例（PowerShell。リポジトリのルートで実行する。<repo_root> はリポジトリのルート）::

    & "C:\\OSGeo4W\\bin\\python-qgis-ltr.bat" -m scripts.make_thesis_lst_map <repo_root> \\
        --survey-extent <EPSG:4326 の都心部の範囲>
    & "C:\\OSGeo4W\\bin\\python-qgis-ltr.bat" -m scripts.make_thesis_lst_map <repo_root> \\
        --survey-extent <EPSG:4326 の都心部の範囲> --observation 20241130_032336 --stretch
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import re
from collections.abc import Mapping
from pathlib import Path

from src.common.config import PRIMARY_OBSERVATION_ID, WGS84_CRS
from src.common.log_setup import configure_logging

logger = logging.getLogger(__name__)

# 観測の識別子（YYYYMMDD_HHMMSS。UTC）の形式
OBSERVATION_ID_PATTERN = re.compile(r"^(\d{4})(\d{2})(\d{2})_\d{6}$")
ROI_RELATIVE_PATH = Path("data") / "gis" / "boundaries" / "hanoi" / "hanoi_ROI_EPSG4326.shp"
STYLE_RELATIVE_PATH = Path("qgis") / "styles" / "lst_colorramp.qml"
# 色の段階を割り当て直すときの、平均から片側に置く段の数（スタイルの 7 段に合わせる）
STRETCH_STEPS_PER_SIDE = 3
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
    parser = argparse.ArgumentParser(description="観測の LST の分布図を描く。")
    parser.add_argument("repo_root", type=Path, help="リポジトリ（worktree）のルート")
    parser.add_argument(
        "--observation",
        default=PRIMARY_OBSERVATION_ID,
        help="観測の識別子（YYYYMMDD_HHMMSS。既定は主採用の観測）",
    )
    parser.add_argument(
        "--stretch",
        action="store_true",
        help=(
            "色の段階を、GeoTIFF の有効画素の LST の平均を中心に標準偏差に合わせた幅へ割り当て直す"
        ),
    )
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


def parse_observation_id(observation_id: str) -> tuple[str, str]:
    """観測の識別子から、LST の年のフォルダ名と論文での日付の表記を作る。

    Args:
        observation_id: 観測の識別子（``YYYYMMDD_HHMMSS``。UTC）。
    Returns:
        (年のフォルダ名, ``YYYY-MM-DD`` の日付)。
    Raises:
        ValueError: 識別子の形式が違う場合。
    """
    match = OBSERVATION_ID_PATTERN.match(observation_id)
    if match is None:
        raise ValueError(
            f"観測の識別子は YYYYMMDD_HHMMSS の形式で指定してください: {observation_id}"
        )
    year, month, day = match.groups()
    return year, f"{year}-{month}-{day}"


def lst_relative_path(observation_id: str) -> Path:
    """観測の LST の GeoTIFF の、リポジトリのルートからの相対パスを返す。

    Args:
        observation_id: 観測の識別子（``YYYYMMDD_HHMMSS``）。
    Returns:
        ``data/satellite/lst/{年}/LST_Landsat8_{観測}Z.tif``。
    """
    year, _ = parse_observation_id(observation_id)
    return Path("data") / "satellite" / "lst" / year / f"LST_Landsat8_{observation_id}Z.tif"


def output_relative_path(observation_id: str) -> Path:
    """既定の出力先の、リポジトリのルートからの相対パスを返す。

    Args:
        observation_id: 観測の識別子（``YYYYMMDD_HHMMSS``）。
    Returns:
        ``images/results/lst_landsat8_hanoi_{観測}.png``。
    """
    parse_observation_id(observation_id)
    return Path("images") / "results" / f"lst_landsat8_hanoi_{observation_id}.png"


def stretched_stops(
    mean: float, std: float, steps_per_side: int = STRETCH_STEPS_PER_SIDE
) -> list[int]:
    """色の段階の値（°C の整数）を、平均を中心に標準偏差に合わせた間隔で作る。

    四捨五入した平均を中心とし、その両側に ``steps_per_side`` 段ずつ置く。間隔は、
    標準偏差に「中心と平均のずれ ÷ ``steps_per_side``」を加えた値を切り上げた整数
    （1 °C 以上）とする。中心が平均からずれても、両端は平均 ± ``steps_per_side`` ×
    標準偏差を必ず含む。凡例を整数で読めるよう、値は整数にそろえる。

    Args:
        mean: LST の平均（°C）。
        std: LST の標準偏差（°C）。正の値。
        steps_per_side: 平均から片側に置く段の数。
    Returns:
        昇順の段の値（``2 * steps_per_side + 1`` 個）。
    Raises:
        ValueError: 平均が有限でない場合、標準偏差が正でない場合。
    """
    if not math.isfinite(mean):
        raise ValueError(f"平均が有限の値ではありません: {mean}")
    if not (math.isfinite(std) and std > 0):
        raise ValueError(f"標準偏差は正の値にしてください: {std}")
    center = round(mean)
    # 中心のずれの分だけ間隔を広げ、片側の端が平均 ± k × 標準偏差に届かなくなるのを防ぐ
    step = max(1, math.ceil(std + abs(center - mean) / steps_per_side))
    return [center + step * k for k in range(-steps_per_side, steps_per_side + 1)]


def finite_mean_std(values: object, nodata: float | None = None) -> tuple[float, float]:
    """LST の画素の値から、有効な画素（NaN・無効値を除く）の平均と標準偏差を求める。

    GEE から出力した LST の GeoTIFF は、無効な画素を NaN で持つ。QGIS のバンドの統計は
    NaN を含めて計算して平均が NaN になるため、numpy で NaN を除いて求める。

    Args:
        values: 画素の値の配列（``numpy.ndarray`` に変換できるもの）。
        nodata: バンドの無効値。``None`` なら NaN だけを除く。
    Returns:
        (平均, 母標準偏差)。
    Raises:
        ValueError: 有効な画素が無い場合。
    """
    import numpy as np

    array = np.asarray(values, dtype=float)
    valid = np.isfinite(array)
    if nodata is not None:
        valid &= array != nodata
    if not valid.any():
        raise ValueError("有効な画素がありません")
    return float(array[valid].mean()), float(array[valid].std())


def read_band_values(path: str) -> tuple[object, float | None]:
    """GeoTIFF の第 1 バンドの値と無効値を GDAL で読む（QGIS 同梱の Python 専用）。

    読み終えたらデータセットを解放する。開いたまま QGIS を終了すると、終了時に
    プロセスが異常終了する（図の出力後でも終了コードが 0 にならない）。

    Args:
        path: GeoTIFF のパス。
    Returns:
        (画素の値の配列, 無効値。無ければ ``None``)。
    Raises:
        ValueError: ファイルを開けない場合。
    """
    from osgeo import gdal

    # データセットを変数に保持しないと、バンドを読む前に解放されて失敗する
    dataset = gdal.Open(path)
    if dataset is None:
        raise ValueError(f"GeoTIFF を開けません: {path}")
    try:
        band = dataset.GetRasterBand(1)
        values = band.ReadAsArray()
        nodata = band.GetNoDataValue()
        band = None
    finally:
        dataset = None
    return values, nodata


def restretch_color_ramp(layer: object, stops: list[int], item_class: type) -> None:
    """読み込んだスタイルの配色を保ったまま、色の段階の値と凡例の表記を置き換える。

    Args:
        layer: 疑似カラーのレンダラを持つ ``QgsRasterLayer``。
        stops: 新しい段の値（昇順。スタイルの段の数と同じ個数）。
        item_class: ``QgsColorRampShader.ColorRampItem``。qgis.core は関数内で import するため
            引数で受け取る。
    Returns:
        None
    Raises:
        ValueError: 段の数がスタイルと違う場合。
    """
    renderer = layer.renderer()
    shader_function = renderer.shader().rasterShaderFunction()
    items = shader_function.colorRampItemList()
    if len(items) != len(stops):
        raise ValueError(f"段の数がスタイル（{len(items)} 段）と違います: {stops}")
    shader_function.setColorRampItemList(
        [
            item_class(value, item.color, f"{value}°C")
            for value, item in zip(stops, items, strict=True)
        ]
    )
    shader_function.setMinimumValue(stops[0])
    shader_function.setMaximumValue(stops[-1])
    renderer.setClassificationMin(stops[0])
    renderer.setClassificationMax(stops[-1])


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


def resolve_output(
    output: Path | None, repo_root: Path, observation_id: str = PRIMARY_OBSERVATION_ID
) -> Path:
    """出力先を決める。

    Args:
        output: 引数で指定された出力先。``None`` なら既定（``images/results/``）。
        repo_root: リポジトリのルート。
        observation_id: 観測の識別子。既定の出力先のファイル名に使う。
    Returns:
        出力先の絶対パス。
    """
    default = output_relative_path(observation_id)
    return resolve_from_root(default if output is None else output, repo_root)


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
    """観測の LST・ROI・都心部の範囲を読み込み、分布図を出力する。

    Args:
        argv: 引数のリスト（スクリプト名を除く）。``None`` ならコマンドラインの引数を使う。
    Returns:
        終了コード（成功で 0）。
    Raises:
        ValueError: 観測の識別子の形式が違う場合、レイヤを読み込めない場合、
            都心部の範囲が EPSG:4326 でない場合。
        RuntimeError: 図の書き出しに失敗した場合。
    """
    configure_logging()
    args = parse_arguments(argv)
    repo_root = args.repo_root.resolve()
    # 形式の誤りは QGIS を起動する前に止める
    _, observation_label = parse_observation_id(args.observation)
    # QGIS 同梱の Python 以外で実行したときに案内を出すため、qgis.core の import より先に確かめる
    prefix_path = qgis_prefix_path(os.environ)

    from qgis.core import (
        QgsApplication,
        QgsColorRampShader,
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
        lst = QgsRasterLayer(str(repo_root / lst_relative_path(args.observation)), "LST")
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
        if args.stretch:
            mean, std = finite_mean_std(*read_band_values(lst.source()))
            stops = stretched_stops(mean, std)
            logger.info(
                "色の段階を割り当て直しました: 平均 %.2f °C・標準偏差 %.2f °C → %s",
                mean,
                std,
                stops,
            )
            restretch_color_ramp(lst, stops, QgsColorRampShader.ColorRampItem)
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
        output = resolve_output(args.output, repo_root, args.observation)
        output.parent.mkdir(parents=True, exist_ok=True)
        result = qf.build_gis_figure(
            "LST",
            "ROI",
            f"Landsat 8 LST {observation_label} － Hanoi ROI",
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
