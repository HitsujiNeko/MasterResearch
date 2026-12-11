"""図のスクリプトで共有する部品と、QGIS 図の印刷レイアウト寸法の計算。

どちらも PyQGIS に依存しないため、通常の ``pytest`` で単体検証できる。

- 図の共通部品: 描画範囲の余白と、matplotlib の図で使う和文フォントの設定・縁取り・
  縮尺のバー。描画のバックエンドは切り替えない（各スクリプトの ``main()`` に任せる）。
- 印刷レイアウトの寸法・位置（mm）の計算。実際のレイアウト構築・PNG 出力は
  :mod:`src.visualization.qgis_figure` が本モジュールの計算結果を用いて行う。

印刷レイアウトの設計の要点:
- 地図フレームの縦横比を描画範囲（ROI）と一致させることで、地図の見切れを防ぐ。
- 凡例が必要な図はページ自体を縦に伸ばし、地図の下に凡例帯を置く（地図は縮めない）。
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from typing import TypeVar

import matplotlib
import numpy as np
from matplotlib import font_manager, patheffects
from matplotlib.axes import Axes
from matplotlib.patches import Rectangle

# レイヤを表す任意の型（QgsMapLayer やレイヤ名）。重ね順の関数を QGIS 非依存に保つため
T = TypeVar("T")

# レイアウト定数（mm）。全図で共通の体裁を保つための基準値。
SIDE_MARGIN_MM = 10.0  # 左右余白
TITLE_TOP_MM = 8.0  # タイトルの上端 y
MAP_TOP_MM = 22.0  # 地図フレームの上端 y
SCALEBAR_INSET_X_MM = 6.0  # スケールバーの地図左端からの差し込み量
SCALEBAR_INSET_Y_MM = 16.0  # スケールバーの地図下端からの差し込み量（枠内に置く）
LEGEND_GAP_MM = 6.0  # 地図下端から凡例帯までの間隔（スケールバーは枠内なので詰められる）
BOTTOM_MARGIN_MM = 8.0  # 凡例帯下端からページ下端までの余白
NONE_BOTTOM_MM = 12.0  # 凡例なし図の、地図下端からページ下端までの余白

# 凡例の種別
LEGEND_NONE = "none"  # 凡例なし（単一シンボル）
LEGEND_ITEMS = "items"  # 項目凡例（カテゴリ値・連続値ラスタ）
_LEGEND_KINDS = (LEGEND_NONE, LEGEND_ITEMS)

# 和文フォントの候補（先頭から順に、インストールされているものを使う）
JAPANESE_FONT_CANDIDATES: tuple[str, ...] = ("Yu Gothic", "Meiryo", "MS Gothic", "Noto Sans CJK JP")

logger = logging.getLogger(__name__)


def configure_japanese_font() -> str | None:
    """インストールされている和文フォントを matplotlib の既定にする。

    Returns:
        設定したフォント名。候補が無い場合は None（文字化けの可能性を警告する）。
    """
    installed = {font.name for font in font_manager.fontManager.ttflist}
    for name in JAPANESE_FONT_CANDIDATES:
        if name in installed:
            matplotlib.rcParams["font.family"] = [name, "DejaVu Sans"]
            return name
    logger.warning("和文フォントが見つかりません。図の日本語が表示されない可能性があります。")
    return None


def halo(color: str, width: float) -> list:
    """文字・記号を背景から浮かせる縁取りの効果を返す。

    Args:
        color: 縁取りの色。
        width: 縁取りの太さ（pt）。

    Returns:
        ``path_effects`` に渡すリスト。
    """
    return [patheffects.withStroke(linewidth=width, foreground=color)]


def draw_split_scalebar_bar(
    axes: Axes, left: float, bottom: float, span: float, height: float, zorder: float
) -> None:
    """縮尺記号の、左が黒・右が白の 2 分割のバーを描く。

    片側だけの単色より読み違いが起きにくい。長さの決め方・位置・注記は図ごとに異なる
    ため、呼び出し側が決める。

    Args:
        axes: 描画先。
        left: バーの左端（データ座標）。
        bottom: バーの下端（データ座標）。
        span: バー全体の長さ（データ座標）。
        height: バーの高さ（データ座標）。
        zorder: 重ね順。
    """
    for index, color in enumerate(("black", "white")):
        axes.add_patch(
            Rectangle(
                (left + span / 2.0 * index, bottom),
                span / 2.0,
                height,
                facecolor=color,
                edgecolor="black",
                linewidth=0.5,
                zorder=zorder,
            )
        )


def expand_extent(
    extent: tuple[float, float, float, float], ratio: float = 0.05
) -> tuple[float, float, float, float]:
    """描画範囲に上下左右へ一定割合のマージンを加えて返す。

    Args:
        extent: ``(xmin, ymin, xmax, ymax)``。
        ratio: 各辺に加えるマージンの割合（幅・高さに対する比）。

    Returns:
        マージンを加えた ``(xmin, ymin, xmax, ymax)``。

    Raises:
        ValueError: 範囲が退化している（幅・高さが 0 以下）か ``ratio`` が負のとき。
    """
    xmin, ymin, xmax, ymax = extent
    if xmax <= xmin or ymax <= ymin:
        raise ValueError(f"退化した範囲です: {extent}")
    if ratio < 0:
        raise ValueError(f"ratio は 0 以上である必要があります: {ratio}")
    dx = (xmax - xmin) * ratio
    dy = (ymax - ymin) * ratio
    return (xmin - dx, ymin - dy, xmax + dx, ymax + dy)


def map_frame_size(
    extent: tuple[float, float, float, float], frame_width_mm: float = 180.0
) -> float:
    """描画範囲の縦横比に一致する地図フレーム高さ（mm）を返す。

    フレーム幅を固定し、フレームの縦横比を範囲（地図単位）の縦横比に合わせることで、
    ``QgsLayoutItemMap.setExtent`` によるフレーム比率への自動拡張（＝ROI の見切れ）を防ぐ。

    Args:
        extent: ``(xmin, ymin, xmax, ymax)``。
        frame_width_mm: 地図フレームの幅（mm）。

    Returns:
        地図フレームの高さ（mm）。

    Raises:
        ValueError: 範囲が退化しているか、フレーム幅が 0 以下のとき。
    """
    xmin, ymin, xmax, ymax = extent
    width = xmax - xmin
    height = ymax - ymin
    if width <= 0 or height <= 0:
        raise ValueError(f"退化した範囲です: {extent}")
    if frame_width_mm <= 0:
        raise ValueError(f"frame_width_mm は正である必要があります: {frame_width_mm}")
    return frame_width_mm * (height / width)


def page_size(
    frame_width_mm: float,
    map_height_mm: float,
    legend_kind: str,
    legend_h_mm: float = 55.0,
) -> tuple[float, float]:
    """ページ寸法 ``(幅, 高さ)``（mm）を返す。

    凡例ありのときは地図を縮めず、地図の下に凡例帯を置く分だけページを縦に伸ばす。

    Args:
        frame_width_mm: 地図フレームの幅（mm）。
        map_height_mm: 地図フレームの高さ（mm）。
        legend_kind: :data:`LEGEND_NONE` か :data:`LEGEND_ITEMS`。
        legend_h_mm: 項目凡例帯の高さ（mm）。``legend_kind`` が items のときのみ使用。

    Returns:
        ``(page_width_mm, page_height_mm)``。

    Raises:
        ValueError: 引数が不正なとき。
    """
    if legend_kind not in _LEGEND_KINDS:
        raise ValueError(f"未知の legend_kind です: {legend_kind}")
    if frame_width_mm <= 0 or map_height_mm <= 0:
        raise ValueError("frame_width_mm・map_height_mm は正である必要があります")
    page_width = frame_width_mm + 2 * SIDE_MARGIN_MM
    map_bottom = MAP_TOP_MM + map_height_mm
    if legend_kind == LEGEND_NONE:
        page_height = map_bottom + NONE_BOTTOM_MM
    else:  # LEGEND_ITEMS
        if legend_h_mm <= 0:
            raise ValueError(f"legend_h_mm は正である必要があります: {legend_h_mm}")
        legend_y = map_bottom + LEGEND_GAP_MM
        page_height = legend_y + legend_h_mm + BOTTOM_MARGIN_MM
    return (page_width, page_height)


def layout_geometry(
    extent: tuple[float, float, float, float],
    frame_width_mm: float = 180.0,
    legend_kind: str = LEGEND_NONE,
    legend_h_mm: float = 55.0,
) -> dict:
    """各レイアウト要素の位置・サイズ（mm）とページ寸法をまとめて返す。

    :mod:`src.visualization.qgis_figure` はこの戻り値に従って印刷レイアウトを組む。

    スケールバーは地図フレームの左下隅（枠内）に置く。凡例と縦に重ならないようにし、
    かつ凡例を全幅で使えるようにするため。

    Returns:
        以下のキーを持つ辞書（値は mm）:

        - ``page``: ``(width, height)``
        - ``map``: ``(x, y, width, height)``
        - ``title``: ``(x, y)``
        - ``scalebar``: ``(x, y)``（地図フレーム内の左下）
        - ``legend``: ``(x, y, width, height)`` または ``None``（凡例なし）
    """
    if legend_kind not in _LEGEND_KINDS:
        raise ValueError(f"未知の legend_kind です: {legend_kind}")
    map_height = map_frame_size(extent, frame_width_mm)
    page = page_size(frame_width_mm, map_height, legend_kind, legend_h_mm)
    map_bottom = MAP_TOP_MM + map_height
    geometry: dict = {
        "page": page,
        "map": (SIDE_MARGIN_MM, MAP_TOP_MM, frame_width_mm, map_height),
        "title": (SIDE_MARGIN_MM, TITLE_TOP_MM),
        "scalebar": (
            SIDE_MARGIN_MM + SCALEBAR_INSET_X_MM,
            map_bottom - SCALEBAR_INSET_Y_MM,
        ),
        "legend": None,
    }
    if legend_kind == LEGEND_ITEMS:
        geometry["legend"] = (
            SIDE_MARGIN_MM,
            map_bottom + LEGEND_GAP_MM,
            frame_width_mm,
            legend_h_mm,
        )
    return geometry


def validate_layer_names(
    roi_name: str,
    data_name: str,
    overlay_names: Sequence[str] = (),
    background_names: Sequence[str] = (),
) -> None:
    """地図に載せるレイヤ名の指定を、レイヤを探す前に検査する。

    重なり順の重複は :func:`map_layer_stack` でも検出できるが、そこではレイヤ
    オブジェクトの表示（``<QgsVectorLayer object at 0x...>``）でしか報告できない。
    名前の段階で検査し、どの名前が問題かを示すために本関数を置く。

    Args:
        roi_name: ROI 枠のレイヤ名。
        data_name: 主題データのレイヤ名。
        overlay_names: 主題データの上に重ねるレイヤ名の並び。
        background_names: 主題データの下に敷くレイヤ名の並び。

    Raises:
        TypeError: ``overlay_names``・``background_names`` に文字列をそのまま渡したとき
            （1 文字ずつのレイヤ名と解釈されてしまうため）。
        ValueError: 同じレイヤ名が 2 回以上現れるとき。
    """
    for arg_name, names in (
        ("overlay_layer_names", overlay_names),
        ("background_layer_names", background_names),
    ):
        if isinstance(names, str):
            raise TypeError(f"{arg_name} は文字列ではなくリストかタプルで渡してください: {names!r}")
    all_names = [roi_name, *overlay_names, data_name, *background_names]
    duplicated = sorted({name for name in all_names if all_names.count(name) > 1})
    if duplicated:
        raise ValueError(f"同じレイヤ名が重複しています: {duplicated}")


def map_layer_stack(
    roi: T,
    data: T,
    overlays: Sequence[T] = (),
    backgrounds: Sequence[T] = (),
) -> tuple[list[T], list[T]]:
    """地図アイテムに渡すレイヤの重ね順と、凡例に載せるレイヤを決める。

    重ね順は上から ROI 枠 → 重ねるレイヤ → 主題データ → 背景（衛星画像など）とする。
    ROI 枠を最上位に置くのは範囲の目安を常に見せるため、背景を最下位に置くのは
    他のレイヤを覆わないためである。凡例には重ねるレイヤと主題データを地図と同じ順で
    載せ、ROI 枠と背景は載せない（範囲の目安と下絵は凡例で説明する対象ではないため）。

    Args:
        roi: ROI 枠のレイヤ（またはその識別子）。
        data: 主題データのレイヤ。
        overlays: 主題データの上に重ねるレイヤ（上から順）。
        backgrounds: 主題データの下に敷くレイヤ（上から順）。

    Returns:
        ``(地図に渡すレイヤ（上から順）, 凡例に載せるレイヤ（上から順）)``。

    Raises:
        ValueError: 同じレイヤが2回以上現れるとき（重ね順が一意に決まらないため）。
    """
    map_layers = [roi, *overlays, data, *backgrounds]
    seen: list[T] = []
    for layer in map_layers:
        if layer in seen:
            raise ValueError(f"同じレイヤが重複しています: {layer!r}")
        seen.append(layer)
    legend_layers = [*overlays, data]
    return map_layers, legend_layers


def present_class_values(
    values: Sequence[float] | np.ndarray,
    nodata: float | None = None,
    filled_values: float | Iterable[float] | None = (),
) -> list[int]:
    """ラスタ値の配列から、実在するクラス値（整数）を昇順で返す。

    カテゴリ値ラスタの凡例を「実際にデータへ現れるクラス」だけに絞るために使う。
    ``nodata``・``filled_values`` と ``NaN`` は除外する。

    ``filled_values`` は、データセット固有の無効値（例: Esri LULC の Clouds(10)）を
    凡例から外したいときに渡す。実在する無効値を凡例に残すか外すかは図ごとの判断の
    ため、除外は強制せず、渡さなければ従来どおり ``nodata`` と ``NaN`` だけを除く。

    Args:
        values: ラスタ画素値の配列（``numpy`` 配列や任意の数値イテラブル）。
        nodata: 除外する無効値（単一値）。``None`` なら除外しない。
        filled_values: 追加で除外する無効値の集合（取得スクリプトの ``FILLED_VALUES``
            をそのまま渡せる）。tuple・list・set などの任意のイテラブルと単一値を
            受け付ける。``None``・空なら追加の除外なし。

    Returns:
        実在クラス値（整数）の昇順リスト。
    """
    if filled_values is None:
        excluded: set[float] = set()
    elif isinstance(filled_values, Iterable):  # tuple・list・set・ndarray・ジェネレータ等
        excluded = {float(v) for v in filled_values}
    else:  # 単一値
        excluded = {float(filled_values)}
    unique = np.unique(np.asarray(values))
    result: list[int] = []
    for value in unique:
        fvalue = float(value)
        if np.isnan(fvalue):
            continue
        if nodata is not None and value == nodata:
            continue
        if fvalue in excluded:  # nodata と同じく丸め前の値で比較する
            continue
        result.append(int(round(fvalue)))
    return result


def shorten_label(label: str) -> str:
    """凡例ラベルから英語括弧部分を除き、日本語部分を返す。

    例: ``"10 天水農地 (Rainfed cropland)"`` -> ``"10 天水農地"``。
    半角スペース＋半角開き括弧 ``" ("`` を区切りとするため、日本語側の全角括弧
    ``（）`` は保持される。

    Args:
        label: 元のラベル文字列。

    Returns:
        短縮後のラベル（前後の空白は除去）。
    """
    return label.split(" (")[0].strip()
