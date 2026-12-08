"""修士論文 2.3 節の、道路と建物の拡大図（都心部と郊外）を描くスクリプト。

OpenStreetMap の道路と GBA の建物は ROI 全域で描くと線や形が見分けられないため、
同じ縮尺の拡大図 2 枚（都心部・郊外）を並べ、データの中身が読み取れる図にする。
図の構成は次のとおり。

- 上段: 拡大図 2 枚（地上で 1.5 km 四方）。衛星画像（Google Satellite）を加工せずに敷き、
  GBA の建物の輪郭を推定高さで塗り分け、OpenStreetMap の道路中心線と 30 m の分析グリッドの
  線を重ねる。道路は道路密度の算出に使う種別（3 区分）とそれ以外を見分けられるようにする。
- 下段: ROI 全域の位置図（拡大した 2 か所の位置）と凡例、データの出典。

座標系は Web メルカトル（EPSG:3857）とする。衛星画像のタイルがこの座標系で配信される
ため、画像を再投影（加工）せずに重ねられる。正角図法のため、EPSG:5897 で作った 30 m の
グリッドのセルは正方形のまま描かれる。座標変換は pyproj（geopandas）で行う。

衛星画像のタイルは :mod:`src.visualization.xyz_tiles` でローカルにキャッシュし、描き直す
たびに取りに行かない。画像の出典は図の中（各拡大図の右下）に書く。

実行例（リポジトリのルートで実行する。worktree で作業中は ``--data-root`` に ``data/`` の
あるチェックアウトのルートを渡す）::

    python -m scripts.make_thesis_roads_buildings_map \\
        --output thesis/figures/roads_buildings_zoom.png
"""

from __future__ import annotations

import argparse
import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pyogrio
from matplotlib import patheffects
from matplotlib.legend import Legend
from matplotlib.legend_handler import HandlerBase
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Rectangle
from PIL import Image
from shapely.geometry import box

from src.common.config import PROJECT_ROOT
from src.common.log_setup import configure_logging
from src.common.paths import prepare_output_path
from src.visualization import xyz_tiles
from src.visualization.water_source_disagreement_map import configure_japanese_font

logger = logging.getLogger(__name__)

# 描画の座標系（Web メルカトル）。衛星画像のタイルと同じ座標系にする
MAP_CRS = "EPSG:3857"

# 拡大図の一辺（地上の長さ, m）
WINDOW_SIZE_M = 1500.0

# 入力データ（--data-root からの相対パス）
ROADS_RELATIVE_PATH = Path("data") / "gis" / "roads" / "hanoi_osm_roads.gpkg"
ROADS_LAYER = "roads"
BUILDINGS_RELATIVE_PATH = Path("data") / "gis" / "buildings" / "hanoi_gba_buildings.gpkg"
BUILDINGS_LAYER = "buildings"
GRID_RELATIVE_PATH = Path("data") / "output" / "grid" / "grid_hanoi.gpkg"
GRID_LAYER = "grid_30m"
ROI_RELATIVE_PATH = Path("data") / "gis" / "boundaries" / "hanoi" / "hanoi_ROI_EPSG4326.shp"
TILE_CACHE_RELATIVE_PATH = Path("data") / "gis" / "raw" / "xyz_tiles"

# 出力の既定（プロジェクトルートからの相対パス）
DEFAULT_OUTPUT_PATH = Path("thesis") / "figures" / "roads_buildings_zoom.png"

# 衛星画像のタイル配信元。出典表記は Google マップの衛星写真の表示（2026-12-05 に 2 か所とも
# 「Imagery ©2026 Airbus, CNES / Airbus, Maxar Technologies」）に Google を加えたもの。
# Google の利用ガイドラインに従い、出典は画像のすぐそば（各拡大図の中）に置く
GOOGLE_SATELLITE = xyz_tiles.TileProvider(
    name="google_satellite",
    url_template="https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}",
    tile_size=256,
    max_zoom=20,
    attribution="Imagery ©2026 Google, Airbus, CNES / Airbus, Maxar Technologies",
)
# タイルのズームレベルは、拡大図の幅の画素数（300 dpi なら約 820 画素）を満たす最小の
# レベルを xyz_tiles.select_zoom で選ぶ（300 dpi では 17。約 1.1 m/画素で 1 か所あたり
# 6〜7 枚四方のタイル）。解像度を上げても衛星画像が引き伸ばされないようにするため

# 道路と建物のデータの出典（図の下端に書く）
DATA_CREDIT = (
    "道路: © OpenStreetMap contributors（ODbL）　"
    "建物: GlobalBuildingAtlas v1.0.0（CC BY-NC 4.0）　"
    "グリッド: 本研究の 30 m 分析グリッド"
)


@dataclass(frozen=True)
class ZoomArea:
    """拡大図 1 枚の対象範囲。

    Attributes:
        key: 小見出しと位置図の記号に使う英字（``a`` など）。
        label: 小見出しの名前。
        lon: 中心の経度（度）。
        lat: 中心の緯度（度）。
    """

    key: str
    label: str
    lon: float
    lat: float


# 拡大する 2 か所（研究者が候補から選んだ場所）
ZOOM_AREAS: tuple[ZoomArea, ...] = (
    ZoomArea("a", "都心部（ホアンキエム湖の北の旧市街）", 105.8495, 21.0355),
    # 郊外はソンタイのドゥオンラムの集落と周りの田畑。図では地名を出さない（研究者の判断）
    ZoomArea("b", "郊外", 105.4730, 21.1560),
)


@dataclass(frozen=True)
class RoadClass:
    """図に描く道路の区分。

    Attributes:
        label: 凡例の名前。
        tags: 区分に含める OpenStreetMap の ``highway`` タグ。
        color: 線の色。
        width: 線の太さ（pt）。
    """

    label: str
    tags: frozenset[str]
    color: str
    width: float


# 道路密度の算出に使う道路の 3 区分。区分の境界は道路データの説明
# （docs/01_planning/gis_data/gis_data_roads.md の 2.2 節）の分類に合わせ、地区幹線
# （tertiary）は一般の車道に入れる。3 区分の和集合は、道路密度の算出
# （src/analysis/urban_params/params/roads.py）の VEHICLE_ROAD_TAGS と一致させる
# （道路密度の定義と図がずれないよう、テストで確かめる）
DENSITY_ROAD_CLASSES: tuple[RoadClass, ...] = (
    RoadClass(
        "幹線道路",
        frozenset(
            {
                "motorway",
                "motorway_link",
                "trunk",
                "trunk_link",
                "primary",
                "primary_link",
                "secondary",
                "secondary_link",
            }
        ),
        "#00c8ff",
        0.9,
    ),
    RoadClass(
        "一般の車道",
        frozenset({"tertiary", "tertiary_link", "residential", "unclassified", "living_street"}),
        "#ffffff",
        0.45,
    ),
    RoadClass("サービス道路", frozenset({"service"}), "#ff5ad2", 0.4),
)
# 道路密度に使わない道路（歩道・自転車道・農道・工事中・地下の道路など）
OTHER_ROAD_CLASS = RoadClass("道路密度に使わない道路", frozenset(), "#ffe066", 0.3)
OTHER_ROAD_DASHES = (2.0, 1.5)
# 道路の線の下に敷く縁取り（衛星画像の上で線を見分けるため）
ROAD_HALO_COLOR = "#000000"
ROAD_HALO_EXTRA_PT = 0.5

# 建物の推定高さの段階の区切り（m）。GBA の高さの中央値は都心部で約 9 m、郊外で約 5 m
HEIGHT_BREAKS_M: tuple[float, ...] = (4.0, 8.0, 12.0, 20.0, 40.0)
HEIGHT_COLORMAP = "YlOrRd"
HEIGHT_MISSING_COLOR = "#9e9e9e"
BUILDING_ALPHA = 0.85
BUILDING_EDGE_COLOR = "#3b0f00"
BUILDING_EDGE_WIDTH = 0.1

# 30 m の分析グリッドの線（白い半透明の細線。一般の車道の白い線とは、縁取りの有無と
# 透明度で見分ける）
GRID_COLOR = "#ffffff"
GRID_ALPHA = 0.35
GRID_WIDTH = 0.2
# 凡例のグリッドの見本の地色（衛星画像の上の見え方に近い暗い色）、線の不透明度と太さ（pt）、
# 見本の中の格子の数（横・縦）。小さな見本でも見えるよう、線は図より濃く太くする
GRID_LEGEND_FACE = "#4f5a45"
GRID_LEGEND_ALPHA = 0.8
GRID_LEGEND_LINE_WIDTH = 0.5
GRID_LEGEND_CELLS = (4, 2)

# 位置図の配色
LOCATOR_ROI_FACE = "#ececec"
LOCATOR_ROI_EDGE = "#6e6e6e"
LOCATOR_MARK_COLOR = "#d7191c"

# 図の寸法（mm）と文字サイズ（pt）
FIGURE_WIDTH_MM = 150.0
OUTER_MARGIN_MM = 3.0
PANEL_GAP_MM = 6.0
PANEL_TITLE_MM = 5.5
LOWER_GAP_MM = 5.0
LOWER_HEIGHT_MM = 34.0
CREDIT_HEIGHT_MM = 5.0
BASE_FONT_PT = 8.0
SCALEBAR_LENGTH_M = 500.0
MM_PER_INCH = 25.4


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """コマンドライン引数を解釈する。

    Args:
        argv: 引数のリスト（スクリプト名を除く）。``None`` ならコマンドラインの引数を使う。
    Returns:
        解釈した引数。
    """
    parser = argparse.ArgumentParser(description="道路と建物の拡大図（都心部と郊外）を描く。")
    parser.add_argument(
        "--data-root",
        type=Path,
        default=PROJECT_ROOT,
        help=(
            "data/ のあるチェックアウトのルート（入力とタイルのキャッシュの基準。"
            "相対パスは現在のディレクトリ基準）"
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="出力 PNG のパス（相対パスはプロジェクトルート基準）",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=300,
        help="出力解像度（衛星画像のズームレベルもこれに合わせて選ぶ）",
    )
    return parser.parse_args(argv)


def classify_road(highway: object, z_order: object) -> str:
    """道路 1 本の図の区分を決める。

    道路密度の算出（``roads._is_vehicle_road``）と同じく、``highway`` タグが
    ``roads.VEHICLE_ROAD_TAGS`` に含まれ、かつ地下（``z_order < 0``）でない道路を
    道路密度に使う道路とみなす。

    Args:
        highway: OpenStreetMap の ``highway`` タグ（欠損は ``None``・NaN）。
        z_order: 重なり順（負は地下）。欠損は地表とみなす。
    Returns:
        区分の名前（:data:`DENSITY_ROAD_CLASSES` か :data:`OTHER_ROAD_CLASS` の ``label``）。
    """
    # 表から取り出した値は numpy の整数型のこともあるため、int / float の判定ではなく欠損で見る
    if z_order is not None and pd.notna(z_order) and float(z_order) < 0:
        return OTHER_ROAD_CLASS.label
    for road_class in DENSITY_ROAD_CLASSES:
        if highway in road_class.tags:
            return road_class.label
    return OTHER_ROAD_CLASS.label


def classify_roads(roads: pd.DataFrame) -> pd.Series:
    """道路の表の各行に図の区分を付ける。

    Args:
        roads: ``highway``・``z_order`` 列を持つ表。
    Returns:
        区分の名前の列（``roads`` と同じ索引）。
    """
    return pd.Series(
        [classify_road(h, z) for h, z in zip(roads["highway"], roads["z_order"], strict=True)],
        index=roads.index,
        dtype=object,
    )


def mercator_scale_factor(lat: float) -> float:
    """Web メルカトルの、緯度 ``lat`` での縮尺の伸び（座標長 / 地上の長さ）を返す。

    Args:
        lat: 緯度（度）。
    Returns:
        ``1 / cos(lat)``。
    """
    return 1.0 / math.cos(math.radians(lat))


def mercator_window(lon: float, lat: float, size_m: float) -> tuple[float, float, float, float]:
    """中心と地上の一辺の長さから、Web メルカトルの正方形の窓を求める。

    Args:
        lon: 中心の経度（度）。
        lat: 中心の緯度（度）。
        size_m: 窓の一辺（地上の長さ, m）。
    Returns:
        ``(x_min, y_min, x_max, y_max)``（EPSG:3857 の m）。
    Raises:
        ValueError: 一辺の長さが正でない場合。
    """
    if size_m <= 0:
        raise ValueError(f"窓の一辺は正の値にしてください: {size_m}")
    x, y = xyz_tiles.lonlat_to_mercator(lon, lat)
    half = size_m / 2.0 * mercator_scale_factor(lat)
    return (x - half, y - half, x + half, y + half)


def window_bounds_in(window: Sequence[float], crs: object) -> tuple[float, float, float, float]:
    """Web メルカトルの窓を覆う、別の座標系での外接矩形を求める。

    Args:
        window: ``(x_min, y_min, x_max, y_max)``（EPSG:3857）。
        crs: 求める座標系（pyproj が解釈できるもの）。
    Returns:
        ``(x_min, y_min, x_max, y_max)``（``crs`` の座標）。
    """
    # 辺の途中の点も変換して外接矩形を取る（4 隅だけだと曲がった辺の膨らみを取りこぼす）
    outline = gpd.GeoSeries([box(*window)], crs=MAP_CRS).segmentize((window[2] - window[0]) / 20.0)
    minx, miny, maxx, maxy = outline.to_crs(crs).total_bounds
    return (float(minx), float(miny), float(maxx), float(maxy))


def read_window(path: Path, layer: str, window: Sequence[float]) -> gpd.GeoDataFrame:
    """ベクタの窓の範囲だけを読み込み、Web メルカトルに変換して窓で切り抜く。

    Args:
        path: GeoPackage などのベクタファイル。
        layer: レイヤ名。
        window: ``(x_min, y_min, x_max, y_max)``（EPSG:3857）。
    Returns:
        窓で切り抜いた地物（EPSG:3857）。
    Raises:
        FileNotFoundError: ファイルが無い場合。
        ValueError: レイヤに座標系が無い場合。
    """
    if not path.exists():
        raise FileNotFoundError(f"入力ファイルがありません: {path}")
    source_crs = pyogrio.read_info(path, layer=layer)["crs"]
    if not source_crs:
        raise ValueError(f"座標系の無いレイヤは読めません: {path}（{layer}）")
    bbox = window_bounds_in(window, source_crs)
    frame = gpd.read_file(path, layer=layer, bbox=bbox)
    if frame.crs is None:
        frame = frame.set_crs(source_crs)
    # 窓の辺に接する面が線・点として残ると、建物の色の配列とずれるため、図形の種類を保つ
    return gpd.clip(frame.to_crs(MAP_CRS), box(*window), keep_geom_type=True)


def height_class_index(heights: Sequence[float] | np.ndarray) -> np.ndarray:
    """建物の推定高さを段階の番号に変える。

    段階は :data:`HEIGHT_BREAKS_M` で区切り、区切りの値は上の段階に入れる
    （例: 4.0 m は「4〜8 m」）。高さが欠損の建物は ``-1`` とする。

    Args:
        heights: 推定高さ（m）。
    Returns:
        段階の番号（0 〜 ``len(HEIGHT_BREAKS_M)``、欠損は -1）。
    """
    values = np.asarray(heights, dtype=float)
    index = np.digitize(values, HEIGHT_BREAKS_M)
    return np.where(np.isnan(values), -1, index)


def height_class_labels() -> list[str]:
    """高さの段階の凡例の文字列を返す。

    Returns:
        低い段階から順の文字列（例: ``"4〜8 m"``）。
    """
    breaks = [f"{value:g}" for value in HEIGHT_BREAKS_M]
    labels = [f"{breaks[0]} m 未満"]
    labels += [f"{low}〜{high} m" for low, high in zip(breaks[:-1], breaks[1:], strict=True)]
    labels.append(f"{breaks[-1]} m 以上")
    return labels


def height_class_colors() -> list[tuple[float, float, float, float]]:
    """高さの段階の塗りの色を返す。

    Returns:
        低い段階から順の RGBA。色の段階の最も淡い端は衛星画像の明るい地面と紛れるため使わない。
    """
    colormap = mpl.colormaps[HEIGHT_COLORMAP]
    count = len(HEIGHT_BREAKS_M) + 1
    return [colormap(value) for value in np.linspace(0.2, 1.0, count)]


def scalebar_span(lat: float, length_m: float) -> float:
    """地上の長さに対応する Web メルカトルの座標長を返す。

    Args:
        lat: 拡大図の中心の緯度（度）。
        length_m: 地上の長さ（m）。
    Returns:
        座標長（EPSG:3857 の m）。
    """
    return length_m * mercator_scale_factor(lat)


@dataclass(frozen=True)
class FigureLayout:
    """図の各要素の配置（図全体に対する割合、``[左, 下, 幅, 高さ]``）と図の寸法。

    Attributes:
        size_inch: 図の幅と高さ（インチ）。
        panels: 拡大図の軸の配置（左から順）。
        locator: 位置図の軸の配置。
        legend: 凡例の軸の配置。
        credit: 出典の軸の配置。
    """

    size_inch: tuple[float, float]
    panels: tuple[tuple[float, float, float, float], ...]
    locator: tuple[float, float, float, float]
    legend: tuple[float, float, float, float]
    credit: tuple[float, float, float, float]


def figure_layout(panel_count: int, width_mm: float = FIGURE_WIDTH_MM) -> FigureLayout:
    """図の寸法と各要素の配置を求める。

    拡大図は同じ大きさの正方形を横に並べ、その下に位置図（正方形）と凡例、最下端に
    出典を置く。

    Args:
        panel_count: 拡大図の枚数。
        width_mm: 図の幅（mm）。
    Returns:
        図の配置。
    Raises:
        ValueError: 拡大図の枚数が 1 未満、または幅が足りず拡大図の幅が正にならない場合。
    """
    if panel_count < 1:
        raise ValueError(f"拡大図は 1 枚以上にしてください: {panel_count}")
    panel_mm = (width_mm - 2 * OUTER_MARGIN_MM - (panel_count - 1) * PANEL_GAP_MM) / panel_count
    if panel_mm <= 0:
        raise ValueError(f"図の幅が足りません: {width_mm} mm")
    height_mm = (
        OUTER_MARGIN_MM
        + PANEL_TITLE_MM
        + panel_mm
        + LOWER_GAP_MM
        + LOWER_HEIGHT_MM
        + CREDIT_HEIGHT_MM
        + OUTER_MARGIN_MM
    )

    def rect(left: float, bottom: float, width: float, height: float) -> tuple:
        """mm の配置を図全体に対する割合に変える。"""
        return (left / width_mm, bottom / height_mm, width / width_mm, height / height_mm)

    panel_bottom = OUTER_MARGIN_MM + CREDIT_HEIGHT_MM + LOWER_HEIGHT_MM + LOWER_GAP_MM
    panels = tuple(
        rect(OUTER_MARGIN_MM + i * (panel_mm + PANEL_GAP_MM), panel_bottom, panel_mm, panel_mm)
        for i in range(panel_count)
    )
    lower_bottom = OUTER_MARGIN_MM + CREDIT_HEIGHT_MM
    locator = rect(OUTER_MARGIN_MM, lower_bottom, LOWER_HEIGHT_MM, LOWER_HEIGHT_MM)
    legend_left = OUTER_MARGIN_MM + LOWER_HEIGHT_MM + PANEL_GAP_MM
    legend_width = width_mm - legend_left - OUTER_MARGIN_MM
    legend = rect(legend_left, lower_bottom, legend_width, LOWER_HEIGHT_MM)
    inner_width = width_mm - 2 * OUTER_MARGIN_MM
    credit = rect(OUTER_MARGIN_MM, OUTER_MARGIN_MM, inner_width, CREDIT_HEIGHT_MM)
    return FigureLayout(
        size_inch=(width_mm / MM_PER_INCH, height_mm / MM_PER_INCH),
        panels=panels,
        locator=locator,
        legend=legend,
        credit=credit,
    )


def _halo(color: str = "black", width: float = 1.6) -> list:
    """文字・線を背景から浮かせる縁取りの効果を返す。

    Args:
        color: 縁取りの色。
        width: 縁取りの太さ（pt）。
    Returns:
        ``path_effects`` に渡すリスト。
    """
    return [patheffects.withStroke(linewidth=width, foreground=color)]


@dataclass(frozen=True)
class AreaLayers:
    """拡大図 1 枚に描く地物（すべて EPSG:3857）。

    Attributes:
        buildings: GBA の建物（``height`` 列を持つ）。
        roads: OpenStreetMap の道路（``highway``・``z_order`` 列を持つ）。
        grid: 30 m の分析グリッドのセル。
    """

    buildings: gpd.GeoDataFrame
    roads: gpd.GeoDataFrame
    grid: gpd.GeoDataFrame


def load_area_layers(window: Sequence[float], data_root: Path) -> AreaLayers:
    """拡大図 1 枚分の建物・道路・グリッドを読み込む。

    Args:
        window: ``(x_min, y_min, x_max, y_max)``（EPSG:3857）。
        data_root: ``data/`` のあるチェックアウトのルート。
    Returns:
        窓で切り抜いた地物。
    """
    buildings = read_window(data_root / BUILDINGS_RELATIVE_PATH, BUILDINGS_LAYER, window)
    roads = read_window(data_root / ROADS_RELATIVE_PATH, ROADS_LAYER, window)
    grid = read_window(data_root / GRID_RELATIVE_PATH, GRID_LAYER, window)
    logger.info("建物 %d 件・道路 %d 本・セル %d 個", len(buildings), len(roads), len(grid))
    return AreaLayers(buildings=buildings, roads=roads, grid=grid)


def _draw_buildings(axes: plt.Axes, buildings: gpd.GeoDataFrame) -> None:
    """建物を推定高さの段階で塗り分けて描く。

    Args:
        axes: 拡大図の軸。
        buildings: 建物（``height`` 列を持つ。EPSG:3857）。
    """
    if buildings.empty:
        return
    colors = height_class_colors()
    index = height_class_index(buildings["height"].to_numpy())
    # 色の指定は RGBA にそろえる（文字列と RGBA が混ざると geopandas が配列にできない）
    missing = mpl.colors.to_rgba(HEIGHT_MISSING_COLOR)
    facecolors = [missing if i < 0 else colors[i] for i in index]
    buildings.plot(
        ax=axes,
        color=facecolors,
        alpha=BUILDING_ALPHA,
        edgecolor=BUILDING_EDGE_COLOR,
        linewidth=BUILDING_EDGE_WIDTH,
        zorder=3,
    )


def road_line_style(road_class: RoadClass, extra_width: float = 0.0) -> dict:
    """道路の区分の線の書式（色・太さ・線種・縁取り）を返す。

    拡大図と凡例の両方でこの書式を使い、描画と凡例がずれないようにする。

    Args:
        road_class: 道路の区分。
        extra_width: 線を太くする量（pt）。凡例の見本を見やすくするために使う。
    Returns:
        matplotlib の線の描画関数に渡すキーワード引数。
    """
    width = road_class.width + extra_width
    linestyle = (0, OTHER_ROAD_DASHES) if road_class is OTHER_ROAD_CLASS else "solid"
    return {
        "color": road_class.color,
        "linewidth": width,
        "linestyle": linestyle,
        "path_effects": [
            patheffects.Stroke(linewidth=width + ROAD_HALO_EXTRA_PT, foreground=ROAD_HALO_COLOR),
            patheffects.Normal(),
        ],
    }


def _draw_roads(axes: plt.Axes, roads: gpd.GeoDataFrame) -> None:
    """道路を区分ごとに描く（道路密度に使わない道路を下、幹線道路を最上位にする）。

    Args:
        axes: 拡大図の軸。
        roads: 道路（``highway``・``z_order`` 列を持つ。EPSG:3857）。
    """
    if roads.empty:
        return
    labels = classify_roads(roads)
    ordered = (OTHER_ROAD_CLASS, *reversed(DENSITY_ROAD_CLASSES))
    for order, road_class in enumerate(ordered):
        subset = roads[labels == road_class.label]
        if subset.empty:
            continue
        subset.plot(ax=axes, zorder=5 + order, **road_line_style(road_class))


def _draw_scalebar(axes: plt.Axes, window: Sequence[float], lat: float) -> None:
    """拡大図の左下にスケールバーを描く。

    Args:
        axes: 拡大図の軸。
        window: 拡大図の範囲（EPSG:3857）。
        lat: 拡大図の中心の緯度（度）。縮尺の伸びの補正に使う。
    """
    x_min, y_min, x_max, y_max = window
    span = scalebar_span(lat, SCALEBAR_LENGTH_M)
    left = x_min + (x_max - x_min) * 0.05
    bottom = y_min + (y_max - y_min) * 0.07
    height = (y_max - y_min) * 0.012
    for i, color in enumerate(("black", "white")):
        axes.add_patch(
            Rectangle(
                (left + span / 2.0 * i, bottom),
                span / 2.0,
                height,
                facecolor=color,
                edgecolor="black",
                linewidth=0.5,
                zorder=20,
            )
        )
    axes.text(
        left + span / 2.0,
        bottom + height * 2.5,
        f"{SCALEBAR_LENGTH_M:g} m",
        ha="center",
        va="bottom",
        color="white",
        fontsize=BASE_FONT_PT * 0.8,
        path_effects=_halo(),
        zorder=20,
    )


def draw_zoom_panel(
    axes: plt.Axes,
    area: ZoomArea,
    window: Sequence[float],
    layers: AreaLayers,
    mosaic: Image.Image,
    mosaic_extent: Sequence[float],
) -> None:
    """拡大図 1 枚を描く（衛星画像・建物・道路・グリッド・スケールバー・出典）。

    Args:
        axes: 描く軸。
        area: 対象範囲。
        window: 拡大図の範囲（EPSG:3857）。
        layers: 窓で切り抜いた地物。
        mosaic: 衛星画像のモザイク。
        mosaic_extent: モザイクの範囲 ``(x_min, y_min, x_max, y_max)``（タイル境界）。
    """
    x_min, y_min, x_max, y_max = mosaic_extent
    # 画像は再投影も色の加工もせず、タイル境界の範囲そのままで敷く
    axes.imshow(mosaic, extent=(x_min, x_max, y_min, y_max), origin="upper", zorder=1)
    _draw_buildings(axes, layers.buildings)
    if not layers.grid.empty:
        layers.grid.boundary.plot(
            ax=axes, color=GRID_COLOR, alpha=GRID_ALPHA, linewidth=GRID_WIDTH, zorder=4
        )
    _draw_roads(axes, layers.roads)
    _draw_scalebar(axes, window, area.lat)
    axes.text(
        0.985,
        0.012,
        GOOGLE_SATELLITE.attribution,
        transform=axes.transAxes,
        ha="right",
        va="bottom",
        color="white",
        fontsize=BASE_FONT_PT * 0.55,
        path_effects=_halo(width=1.2),
        zorder=21,
    )
    axes.set_xlim(window[0], window[2])
    axes.set_ylim(window[1], window[3])
    axes.set_aspect("equal")
    axes.set_xticks([])
    axes.set_yticks([])
    axes.set_title(f"({area.key}) {area.label}", fontsize=BASE_FONT_PT, loc="left", pad=3)


def draw_locator(axes: plt.Axes, roi: gpd.GeoDataFrame, areas: Sequence[ZoomArea]) -> None:
    """ROI 全域の位置図に、拡大した場所を記号で示す。

    拡大した範囲（1.5 km 四方）は ROI に比べて小さく、実寸の枠では見えないため、
    中心に記号と英字を置く。

    Args:
        axes: 位置図の軸。
        roi: ROI（EPSG:3857）。
        areas: 拡大した場所。
    """
    roi.plot(ax=axes, facecolor=LOCATOR_ROI_FACE, edgecolor=LOCATOR_ROI_EDGE, linewidth=0.5)
    for area in areas:
        x, y = xyz_tiles.lonlat_to_mercator(area.lon, area.lat)
        axes.plot(
            x,
            y,
            marker="s",
            markersize=5,
            markerfacecolor="none",
            markeredgecolor=LOCATOR_MARK_COLOR,
            markeredgewidth=1.2,
        )
        axes.annotate(
            area.key,
            (x, y),
            xytext=(4, 3),
            textcoords="offset points",
            color=LOCATOR_MARK_COLOR,
            fontsize=BASE_FONT_PT,
            fontweight="bold",
            path_effects=_halo("white", 1.6),
        )
    minx, miny, maxx, maxy = roi.total_bounds
    # 位置図の軸は正方形のため、ROI の長い辺に合わせて正方形の範囲にする
    half = max(maxx - minx, maxy - miny) / 2.0 * 1.04
    center_x, center_y = (minx + maxx) / 2.0, (miny + maxy) / 2.0
    axes.set_xlim(center_x - half, center_x + half)
    axes.set_ylim(center_y - half, center_y + half)
    axes.set_aspect("equal")
    axes.set_xticks([])
    axes.set_yticks([])
    axes.set_title("位置（ROI 全域）", fontsize=BASE_FONT_PT * 0.85, pad=2)


# 凡例の道路の見本を太くする量（pt）
LEGEND_ROAD_EXTRA_PT = 0.4


class GridSample:
    """凡例で分析グリッドの見本を表す目印（描き方は :class:`GridLegendHandler` が決める）。"""


class GridLegendHandler(HandlerBase):
    """分析グリッドの見本（暗い地に白い格子線）を凡例に描く。"""

    def create_artists(
        self,
        legend: Legend,
        orig_handle: object,
        xdescent: float,
        ydescent: float,
        width: float,
        height: float,
        fontsize: float,
        trans: object,
    ) -> list:
        """見本の地と格子線を作る。

        Args:
            legend: 凡例。
            orig_handle: 見本の目印（:class:`GridSample`）。
            xdescent: 見本の左端のずれ。
            ydescent: 見本の下端のずれ。
            width: 見本の幅。
            height: 見本の高さ。
            fontsize: 凡例の文字サイズ。
            trans: 見本の座標変換。
        Returns:
            地の矩形と格子線のリスト。
        """
        left, bottom = -xdescent, -ydescent
        artists: list = [
            Rectangle((left, bottom), width, height, facecolor=GRID_LEGEND_FACE, linewidth=0)
        ]
        line_color = mpl.colors.to_rgba(GRID_COLOR, GRID_LEGEND_ALPHA)
        columns, rows = GRID_LEGEND_CELLS
        for i in range(columns + 1):
            x = left + width * i / columns
            artists.append(Line2D([x, x], [bottom, bottom + height]))
        for j in range(rows + 1):
            y = bottom + height * j / rows
            artists.append(Line2D([left, left + width], [y, y]))
        for artist in artists:
            artist.set_transform(trans)
            if isinstance(artist, Line2D):
                artist.set_color(line_color)
                artist.set_linewidth(GRID_LEGEND_LINE_WIDTH)
        return artists


def draw_legend(axes: plt.Axes, has_missing_height: bool) -> list:
    """凡例（建物の推定高さ・道路の区分・分析グリッド）を描く。

    Args:
        axes: 凡例の軸。
        has_missing_height: 高さが欠損の建物を描いたか（描いたときだけ凡例に載せる）。
    Returns:
        描いた凡例（建物・道路・分析グリッドの順）。
    """
    axes.set_axis_off()
    building_handles = [
        Patch(facecolor=color, edgecolor=BUILDING_EDGE_COLOR, linewidth=0.3, label=label)
        for color, label in zip(height_class_colors(), height_class_labels(), strict=True)
    ]
    if has_missing_height:
        building_handles.append(Patch(facecolor=HEIGHT_MISSING_COLOR, label="高さなし"))
    road_handles = [
        Line2D([], [], label=road_class.label, **road_line_style(road_class, LEGEND_ROAD_EXTRA_PT))
        for road_class in (*DENSITY_ROAD_CLASSES, OTHER_ROAD_CLASS)
    ]
    # グリッドは OpenStreetMap とは別のもののため、道路とは別の凡例にする
    common = {
        "frameon": False,
        "fontsize": BASE_FONT_PT * 0.8,
        "title_fontsize": BASE_FONT_PT * 0.85,
        "alignment": "left",
        "handlelength": 1.8,
        "borderaxespad": 0.0,
    }
    groups = (
        (building_handles, [h.get_label() for h in building_handles], "建物（GBA の推定高さ）"),
        (road_handles, [h.get_label() for h in road_handles], "道路（OpenStreetMap）"),
        ([GridSample()], ["30 m のセルの境界"], "分析グリッド"),
    )
    anchors = ((0.0, 1.0), (0.42, 1.0), (0.42, 0.30))
    legends = []
    for (handles, labels, title), anchor in zip(groups, anchors, strict=True):
        # axes.legend() は直前の凡例を置き換えるため、Legend を直接作って 1 回だけ加える
        legend = Legend(
            axes,
            handles,
            labels,
            title=title,
            loc="upper left",
            bbox_to_anchor=anchor,
            handler_map={GridSample: GridLegendHandler()},
            **common,
        )
        axes.add_artist(legend)
        legends.append(legend)
    return legends


# 窓（EPSG:3857）と拡大図の幅の画素数を受け取り、衛星画像のモザイクとその範囲を返す関数
MosaicFetcher = Callable[
    [tuple[float, float, float, float], int],
    tuple[Image.Image, tuple[float, float, float, float]],
]


def build_figure(
    output_path: Path,
    area_layers: Sequence[AreaLayers],
    roi: gpd.GeoDataFrame,
    fetch_mosaic: MosaicFetcher,
    areas: Sequence[ZoomArea] = ZOOM_AREAS,
    dpi: int = 300,
) -> Path:
    """拡大図・位置図・凡例を組み、PNG に書き出す。

    Args:
        output_path: 出力 PNG のパス（親ディレクトリは作成済みであること）。
        area_layers: 各拡大図の地物（``areas`` と同じ順）。
        roi: ROI（EPSG:3857）。
        fetch_mosaic: 窓（EPSG:3857）と拡大図の幅の画素数を受け取り、衛星画像のモザイクと
            その範囲を返す関数。
        areas: 拡大する場所。
        dpi: 出力解像度。
    Returns:
        書き出した PNG のパス。
    Raises:
        ValueError: ``area_layers`` と ``areas`` の数が違う場合。
    """
    if len(area_layers) != len(areas):
        raise ValueError(f"地物の数（{len(area_layers)}）と場所の数（{len(areas)}）が違います")
    layout = figure_layout(len(areas))
    figure = plt.figure(figsize=layout.size_inch)
    try:
        for rect, area, layers in zip(layout.panels, areas, area_layers, strict=True):
            window = mercator_window(area.lon, area.lat, WINDOW_SIZE_M)
            width_px = math.ceil(rect[2] * layout.size_inch[0] * dpi)
            mosaic, mosaic_extent = fetch_mosaic(window, width_px)
            draw_zoom_panel(figure.add_axes(rect), area, window, layers, mosaic, mosaic_extent)
        draw_locator(figure.add_axes(layout.locator), roi, areas)
        has_missing = any(layers.buildings["height"].isna().any() for layers in area_layers)
        draw_legend(figure.add_axes(layout.legend), has_missing)
        credit_axes = figure.add_axes(layout.credit)
        credit_axes.set_axis_off()
        credit_axes.text(0.0, 0.5, DATA_CREDIT, ha="left", va="center", fontsize=BASE_FONT_PT * 0.7)
        figure.savefig(output_path, dpi=dpi, facecolor="white")
    finally:
        plt.close(figure)
    return output_path


def main(argv: list[str] | None = None) -> int:
    """入力を読み込み、道路と建物の拡大図を書き出す。

    Args:
        argv: 引数のリスト（スクリプト名を除く）。``None`` ならコマンドラインの引数を使う。
    Returns:
        終了コード（成功で 0）。
    """
    configure_logging()
    args = parse_arguments(argv)
    # 他から import されうるスクリプトのため、描画の設定は main() の中で行う
    mpl.use("Agg")
    configure_japanese_font()
    plt.rcParams["axes.unicode_minus"] = False

    data_root = args.data_root.resolve()
    area_layers = []
    for area in ZOOM_AREAS:
        logger.info("読み込み中: (%s) %s", area.key, area.label)
        window = mercator_window(area.lon, area.lat, WINDOW_SIZE_M)
        area_layers.append(load_area_layers(window, data_root))
    roi_path = data_root / ROI_RELATIVE_PATH
    if not roi_path.exists():
        raise FileNotFoundError(f"ROI のファイルがありません: {roi_path}")
    roi = gpd.read_file(roi_path).to_crs(MAP_CRS)
    cache_dir = data_root / TILE_CACHE_RELATIVE_PATH

    def fetch(window: tuple[float, float, float, float], width_px: int) -> tuple:
        """衛星画像のモザイクを取得する（キャッシュがあればそれを使う）。"""
        zoom = xyz_tiles.select_zoom(window, width_px, GOOGLE_SATELLITE)
        logger.info("衛星画像のズームレベル: %d（拡大図の幅 %d 画素）", zoom, width_px)
        return xyz_tiles.fetch_mosaic(window, zoom, GOOGLE_SATELLITE, cache_dir=cache_dir)

    output = prepare_output_path(args.output)
    build_figure(output, area_layers, roi, fetch, dpi=args.dpi)
    print(f"図を書き出しました: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
