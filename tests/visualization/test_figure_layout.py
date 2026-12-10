"""figure_layout.py（図の共通部品と、QGIS非依存のレイアウト計算）のテスト。"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import matplotlib
import matplotlib.pyplot as plt
import numpy as np
import pytest
from matplotlib import font_manager
from matplotlib.colors import to_rgba

from src.visualization.figure_layout import (
    JAPANESE_FONT_CANDIDATES,
    LEGEND_ITEMS,
    LEGEND_NONE,
    MAP_TOP_MM,
    NONE_BOTTOM_MM,
    SIDE_MARGIN_MM,
    configure_japanese_font,
    draw_split_scalebar_bar,
    expand_extent,
    halo,
    layout_geometry,
    map_frame_size,
    map_layer_stack,
    page_size,
    present_class_values,
    shorten_label,
    validate_layer_names,
)

# ハノイ ROI + 5%マージン相当の代表的な描画範囲（EPSG:4326）
HANOI_EXTENT = (105.2515, 20.5235, 106.0566, 21.4262)


def test_expand_extent_expands_each_side() -> None:
    """各辺に幅・高さの割合分だけマージンが加わる。"""
    result = expand_extent((0.0, 0.0, 10.0, 20.0), ratio=0.1)
    assert result == pytest.approx((-1.0, -2.0, 11.0, 22.0))


def test_expand_extent_zero_ratio_is_identity() -> None:
    """ratio=0 なら範囲は変わらない。"""
    extent = (105.0, 20.0, 106.0, 21.0)
    assert expand_extent(extent, ratio=0.0) == pytest.approx(extent)


@pytest.mark.parametrize(
    "extent",
    [(0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 1.0, 0.0), (1.0, 1.0, 0.0, 0.0)],
)
def test_expand_extent_rejects_degenerate(extent) -> None:
    """退化した範囲は ValueError。"""
    with pytest.raises(ValueError):
        expand_extent(extent)


def test_expand_extent_rejects_negative_ratio() -> None:
    """負の ratio は ValueError。"""
    with pytest.raises(ValueError):
        expand_extent((0.0, 0.0, 1.0, 1.0), ratio=-0.1)


def test_map_frame_size_matches_extent_aspect() -> None:
    """フレーム高さは幅×(範囲高さ/範囲幅)。縦横比が範囲に一致する。"""
    # 幅2・高さ1 の範囲 → フレーム幅180 なら高さ90
    assert map_frame_size((0.0, 0.0, 2.0, 1.0), frame_width_mm=180.0) == pytest.approx(90.0)


def test_map_frame_size_square_extent() -> None:
    """正方形の範囲ではフレームも正方形。"""
    assert map_frame_size((0.0, 0.0, 1.0, 1.0), frame_width_mm=180.0) == pytest.approx(180.0)


def test_map_frame_size_hanoi_aspect() -> None:
    """ハノイ範囲でフレーム縦横比が範囲の縦横比に一致する（見切れ防止の核）。"""
    xmin, ymin, xmax, ymax = HANOI_EXTENT
    frame_w = 180.0
    frame_h = map_frame_size(HANOI_EXTENT, frame_w)
    assert frame_w / frame_h == pytest.approx((xmax - xmin) / (ymax - ymin))


def test_map_frame_size_rejects_bad_input() -> None:
    """退化範囲・非正のフレーム幅は ValueError。"""
    with pytest.raises(ValueError):
        map_frame_size((0.0, 0.0, 0.0, 1.0), frame_width_mm=180.0)
    with pytest.raises(ValueError):
        map_frame_size((0.0, 0.0, 1.0, 1.0), frame_width_mm=0.0)


def test_page_size_none_legend() -> None:
    """凡例なし: ページ高さ = 地図上端 + 地図高さ + 下部余白。"""
    width, height = page_size(180.0, 202.0, LEGEND_NONE)
    assert width == pytest.approx(180.0 + 2 * SIDE_MARGIN_MM)
    assert height == pytest.approx(MAP_TOP_MM + 202.0 + NONE_BOTTOM_MM)


def test_page_size_items_legend_is_taller_than_none() -> None:
    """項目凡例ありは、同じ地図高さの凡例なしよりページが高い。"""
    _, none_h = page_size(180.0, 202.0, LEGEND_NONE)
    _, items_h = page_size(180.0, 202.0, LEGEND_ITEMS, legend_h_mm=55.0)
    assert items_h > none_h


def test_page_size_rejects_unknown_kind() -> None:
    """未知の legend_kind は ValueError。"""
    with pytest.raises(ValueError):
        page_size(180.0, 202.0, "bogus")


@pytest.mark.parametrize(
    ("frame_w", "map_h", "kind", "legend_h"),
    [
        (0.0, 202.0, LEGEND_NONE, 55.0),
        (180.0, 0.0, LEGEND_NONE, 55.0),
        (180.0, 202.0, LEGEND_ITEMS, 0.0),
    ],
)
def test_page_size_rejects_nonpositive_dimensions(frame_w, map_h, kind, legend_h) -> None:
    """フレーム幅・地図高さ・凡例帯高さが 0 以下なら ValueError。"""
    with pytest.raises(ValueError):
        page_size(frame_w, map_h, kind, legend_h)


def test_layout_geometry_rejects_unknown_kind() -> None:
    """layout_geometry も未知の legend_kind を弾く。"""
    with pytest.raises(ValueError):
        layout_geometry(HANOI_EXTENT, legend_kind="bogus")


def test_layout_geometry_none_has_no_legend() -> None:
    """凡例なしでは legend は None、page は page_size と一致する。"""
    geom = layout_geometry(HANOI_EXTENT, frame_width_mm=180.0, legend_kind=LEGEND_NONE)
    assert geom["legend"] is None
    map_h = map_frame_size(HANOI_EXTENT, 180.0)
    assert geom["map"] == pytest.approx((SIDE_MARGIN_MM, MAP_TOP_MM, 180.0, map_h))
    assert geom["page"] == pytest.approx(page_size(180.0, map_h, LEGEND_NONE))


def test_layout_geometry_items_has_legend_rect() -> None:
    """項目凡例では legend が (x, y, w, h) を持ち、地図の下に置かれる。"""
    geom = layout_geometry(
        HANOI_EXTENT, frame_width_mm=180.0, legend_kind=LEGEND_ITEMS, legend_h_mm=55.0
    )
    assert geom["legend"] is not None
    legend_x, legend_y, legend_w, legend_h = geom["legend"]
    map_x, map_y, map_w, map_h = geom["map"]
    assert legend_x == pytest.approx(map_x)
    assert legend_w == pytest.approx(map_w)
    assert legend_h == pytest.approx(55.0)
    assert legend_y > map_y + map_h  # 地図の下端より下にある


def test_layout_geometry_scalebar_inside_map() -> None:
    """スケールバーは地図フレームの内側（下端より上）に置かれ、凡例と重ならない。"""
    geom = layout_geometry(
        HANOI_EXTENT, frame_width_mm=180.0, legend_kind=LEGEND_ITEMS, legend_h_mm=55.0
    )
    map_x, map_y, map_w, map_h = geom["map"]
    sb_x, sb_y = geom["scalebar"]
    legend_y = geom["legend"][1]
    assert map_y < sb_y < map_y + map_h  # 地図フレームの内側
    assert sb_y < legend_y  # 凡例より上（重ならない）


def test_present_class_values_excludes_nodata_and_sorts() -> None:
    """nodata を除外し、実在クラス値を昇順の整数で返す。"""
    values = np.array([[0, 10, 20], [10, 190, 0], [210, 20, 20]])
    assert present_class_values(values, nodata=0) == [10, 20, 190, 210]


def test_present_class_values_keeps_all_without_nodata() -> None:
    """nodata=None なら全クラスを残す。"""
    values = np.array([0, 0, 5, 5, 12])
    assert present_class_values(values, nodata=None) == [0, 5, 12]


def test_present_class_values_skips_nan() -> None:
    """NaN は nodata 指定の有無に関わらず除外される。"""
    values = np.array([10.0, np.nan, 20.0, np.nan])
    assert present_class_values(values, nodata=None) == [10, 20]


def test_present_class_values_rounds_floats() -> None:
    """浮動小数のクラス値は四捨五入して整数化する。"""
    values = np.array([9.6, 9.6, 20.4])
    assert present_class_values(values, nodata=None) == [10, 20]


# Esri LULC 相当: 0=No Data、10=Clouds（取得スクリプトの FILLED_VALUES = (0, 10)）
ESRI_LIKE_VALUES = np.array([[0, 1, 2], [5, 7, 10], [10, 11, 0]])


def test_present_class_values_excludes_multiple_filled_values() -> None:
    """filled_values に渡した複数の無効値をすべて除外する。"""
    assert present_class_values(ESRI_LIKE_VALUES, filled_values=(0, 10)) == [1, 2, 5, 7, 11]


def test_present_class_values_excludes_single_element_filled_values() -> None:
    """要素 1 つの filled_values はその値だけを除外する。"""
    assert present_class_values(ESRI_LIKE_VALUES, filled_values=(10,)) == [0, 1, 2, 5, 7, 11]


def test_present_class_values_accepts_scalar_filled_values() -> None:
    """スカラーの filled_values は要素 1 つの集合と同じに扱う。"""
    assert present_class_values(ESRI_LIKE_VALUES, filled_values=10) == present_class_values(
        ESRI_LIKE_VALUES, filled_values=(10,)
    )


@pytest.mark.parametrize(
    "filled_values",
    [[0, 10], {0, 10}, frozenset({0, 10}), np.array([0, 10]), (v for v in (0, 10))],
    ids=["list", "set", "frozenset", "ndarray", "generator"],
)
def test_present_class_values_accepts_any_iterable_filled_values(filled_values) -> None:
    """filled_values は tuple 以外のイテラブル（list・set・ndarray・ジェネレータ）も受け付ける。"""
    assert present_class_values(ESRI_LIKE_VALUES, filled_values=filled_values) == [1, 2, 5, 7, 11]


def test_present_class_values_excludes_filled_values_from_uint8() -> None:
    """実データ（Esri LULC は uint8）と同じ型の配列でも filled_values が一致判定される。"""
    values = ESRI_LIKE_VALUES.astype(np.uint8)
    assert present_class_values(values, filled_values=(0, 10)) == [1, 2, 5, 7, 11]


@pytest.mark.parametrize("filled_values", [None, (), []])
def test_present_class_values_without_filled_values_matches_default(filled_values) -> None:
    """filled_values が None・空なら、渡さない場合（従来の挙動）と同じ結果になる。"""
    expected = present_class_values(ESRI_LIKE_VALUES, nodata=0)
    assert expected == [1, 2, 5, 7, 10, 11]
    assert present_class_values(ESRI_LIKE_VALUES, nodata=0, filled_values=filled_values) == (
        expected
    )


def test_present_class_values_combines_nodata_and_filled_values() -> None:
    """nodata と filled_values は和集合として除外される（重複していてもよい）。"""
    assert present_class_values(ESRI_LIKE_VALUES, nodata=0, filled_values=(10,)) == [
        1,
        2,
        5,
        7,
        11,
    ]
    assert present_class_values(ESRI_LIKE_VALUES, nodata=0, filled_values=(0, 10)) == [
        1,
        2,
        5,
        7,
        11,
    ]


def test_present_class_values_ignores_absent_filled_values() -> None:
    """データに現れない値を filled_values に含めても結果は変わらない。"""
    assert present_class_values(ESRI_LIKE_VALUES, filled_values=(250, 255)) == (
        present_class_values(ESRI_LIKE_VALUES)
    )


def test_present_class_values_compares_filled_values_before_rounding() -> None:
    """filled_values は nodata と同じく丸め前の値で比較する（丸め後に一致しても除外しない）。"""
    values = np.array([9.6, 10.0, 20.0])
    assert present_class_values(values, filled_values=(10,)) == [10, 20]


def test_shorten_label_removes_english_parenthetical() -> None:
    """半角スペース＋半角括弧以降を除き、日本語の全角括弧は残す。"""
    assert shorten_label("10 天水農地 (Rainfed cropland)") == "10 天水農地"
    assert (
        shorten_label("12 樹木・低木被覆農地（果樹園） (Tree or shrub cover (Orchard))")
        == "12 樹木・低木被覆農地（果樹園）"
    )


def test_shorten_label_without_parenthetical_is_unchanged() -> None:
    """英語括弧がなければそのまま返す。"""
    assert shorten_label("190 不透水面") == "190 不透水面"


def test_map_layer_stack_defaults_keep_roi_above_data() -> None:
    """重ねる・敷くレイヤを渡さなければ、従来どおり ROI 枠と主題データだけになる。"""
    map_layers, legend_layers = map_layer_stack("roi", "data")
    assert map_layers == ["roi", "data"]
    assert legend_layers == ["data"]


def test_map_layer_stack_orders_overlays_and_backgrounds() -> None:
    """上から ROI 枠・重ねるレイヤ・主題データ・背景の順に並び、凡例は背景と ROI 枠を除く。"""
    map_layers, legend_layers = map_layer_stack(
        "roi", "data", overlays=["gba", "dc_other"], backgrounds=["satellite"]
    )
    assert map_layers == ["roi", "gba", "dc_other", "data", "satellite"]
    assert legend_layers == ["gba", "dc_other", "data"]


def test_map_layer_stack_rejects_duplicate_layer() -> None:
    """同じレイヤを2回指定すると重ね順が一意に決まらないため、エラーにする。"""
    with pytest.raises(ValueError, match="重複"):
        map_layer_stack("roi", "data", overlays=["data"])
    with pytest.raises(ValueError, match="重複"):
        map_layer_stack("roi", "data", backgrounds=["roi"])


def test_validate_layer_names_accepts_distinct_names() -> None:
    """名前が重ならず、並びをリスト・タプルで渡せば例外を出さない。"""
    validate_layer_names("範囲", "DC", ["GBA", "DC 他"], ("衛星画像",))
    validate_layer_names("範囲", "DC")


def test_validate_layer_names_rejects_plain_string() -> None:
    """文字列をそのまま渡すと 1 文字ずつの名前になるため、型の誤りとして止める。"""
    with pytest.raises(TypeError, match="overlay_layer_names"):
        validate_layer_names("範囲", "DC", overlay_names="GBA")
    with pytest.raises(TypeError, match="background_layer_names"):
        validate_layer_names("範囲", "DC", background_names="衛星画像")


def test_validate_layer_names_reports_duplicated_name() -> None:
    """重複したレイヤ名を、エラーの文面に名前のまま示す。"""
    with pytest.raises(ValueError, match="GBA"):
        validate_layer_names("範囲", "DC", ["GBA"], ["GBA"])
    with pytest.raises(ValueError, match="DC"):
        validate_layer_names("範囲", "DC", ["DC"])


def test_map_layer_stack_accepts_objects_compared_by_identity() -> None:
    """値で比較しないオブジェクト（レイヤオブジェクト相当）も同一性で重複を判定する。"""
    roi, data, sat = object(), object(), object()
    map_layers, _ = map_layer_stack(roi, data, backgrounds=[sat])
    assert map_layers == [roi, data, sat]
    with pytest.raises(ValueError, match="重複"):
        map_layer_stack(roi, data, backgrounds=[data])


@pytest.mark.parametrize(
    ("installed", "expected"),
    [
        (JAPANESE_FONT_CANDIDATES, JAPANESE_FONT_CANDIDATES[0]),
        # 候補の並び順で選ぶ（インストール済みフォントの並び順ではない）
        (("Noto Sans CJK JP", "Meiryo"), "Meiryo"),
    ],
)
def test_configure_japanese_font_uses_first_installed_candidate(
    monkeypatch: pytest.MonkeyPatch, installed: tuple[str, ...], expected: str
) -> None:
    """インストール済みの候補のうち、先頭のものを既定のフォントにする。"""
    fonts = [SimpleNamespace(name=name) for name in installed]
    monkeypatch.setattr(font_manager.fontManager, "ttflist", fonts)
    with matplotlib.rc_context():
        assert configure_japanese_font() == expected
        assert matplotlib.rcParams["font.family"] == [expected, "DejaVu Sans"]


def test_configure_japanese_font_warns_without_candidates(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """候補が 1 つも無ければ、設定を変えずに警告して None を返す。"""
    monkeypatch.setattr(font_manager.fontManager, "ttflist", [SimpleNamespace(name="Arial")])
    with matplotlib.rc_context(), caplog.at_level(logging.WARNING):
        before = list(matplotlib.rcParams["font.family"])
        assert configure_japanese_font() is None
        assert matplotlib.rcParams["font.family"] == before
    assert "和文フォントが見つかりません" in caplog.text


def test_halo_returns_stroke_with_given_color_and_width() -> None:
    """指定した色と太さの縁取りを 1 つ返す。"""
    effects = halo("white", 1.6)
    assert len(effects) == 1
    # matplotlib は縁取りの設定を非公開属性に持つ
    assert effects[0]._gc == {"linewidth": 1.6, "foreground": "white"}


def test_draw_split_scalebar_bar_draws_two_halves() -> None:
    """左が黒・右が白の同じ長さの矩形を、指定の位置と重ね順で描く。"""
    figure, axes = plt.subplots()
    try:
        draw_split_scalebar_bar(axes, 10.0, 20.0, 8.0, 2.0, zorder=7)
        left_half, right_half = axes.patches
        assert left_half.get_xy() == pytest.approx((10.0, 20.0))
        assert right_half.get_xy() == pytest.approx((14.0, 20.0))
        for patch, color in ((left_half, "black"), (right_half, "white")):
            assert patch.get_width() == pytest.approx(4.0)
            assert patch.get_height() == pytest.approx(2.0)
            assert patch.get_facecolor() == to_rgba(color)
            assert patch.get_edgecolor() == to_rgba("black")
            assert patch.get_linewidth() == pytest.approx(0.5)
            assert patch.get_zorder() == 7
    finally:
        plt.close(figure)
