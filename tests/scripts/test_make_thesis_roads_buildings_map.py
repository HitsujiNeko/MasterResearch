"""scripts/make_thesis_roads_buildings_map.py のテスト。

道路の区分（道路密度の定義との一致）、窓の計算、窓での切り抜き、高さの段階、図の配置と、
小さな合成データでの作図を検証する。衛星画像のタイルは取得せず、単色の画像で代える。
"""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path
from types import ModuleType

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from PIL import Image
from pyproj import Geod
from shapely.geometry import LineString, box

from src.analysis.urban_params.params.roads import VEHICLE_ROAD_TAGS

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "make_thesis_roads_buildings_map.py"


def _load_target() -> ModuleType:
    """対象スクリプトをモジュールとして読み込む。"""
    spec = importlib.util.spec_from_file_location("make_thesis_roads_buildings_map", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


target = _load_target()

# 旧市街の中心（拡大図 (a) と同じ場所）
CENTER_LON = 105.8495
CENTER_LAT = 21.0355


class TestRoadClasses:
    """道路の区分を検証する。"""

    def test_density_classes_match_vehicle_road_tags(self) -> None:
        """図の 3 区分の和集合が、道路密度の算出に使う種別と一致する。"""
        union = frozenset().union(*(c.tags for c in target.DENSITY_ROAD_CLASSES))
        assert union == VEHICLE_ROAD_TAGS

    def test_density_classes_do_not_overlap(self) -> None:
        """1 つの種別が 2 つの区分に入らない。"""
        total = sum(len(c.tags) for c in target.DENSITY_ROAD_CLASSES)
        union = frozenset().union(*(c.tags for c in target.DENSITY_ROAD_CLASSES))
        assert total == len(union)

    @pytest.mark.parametrize(
        ("highway", "expected"),
        [
            ("primary", "幹線道路"),
            ("tertiary_link", "幹線道路"),
            ("residential", "一般の車道"),
            ("living_street", "一般の車道"),
            ("service", "サービス道路"),
            ("footway", "道路密度に使わない道路"),
            ("track", "道路密度に使わない道路"),
        ],
    )
    def test_classify_by_highway_tag(self, highway: str, expected: str) -> None:
        """highway タグで区分が決まる。"""
        assert target.classify_road(highway, 0) == expected

    def test_underground_road_is_not_used_for_density(self) -> None:
        """地下（z_order < 0）の車道は、道路密度に使わない道路とする。"""
        assert target.classify_road("primary", -5) == target.OTHER_ROAD_CLASS.label

    def test_missing_values(self) -> None:
        """highway の欠損は使わない道路、z_order の欠損は地表とみなす。"""
        assert target.classify_road(None, 0) == target.OTHER_ROAD_CLASS.label
        assert target.classify_road("service", None) == "サービス道路"
        assert target.classify_road("service", float("nan")) == "サービス道路"

    def test_classify_roads_handles_numpy_integers(self) -> None:
        """表から取り出した numpy の整数の z_order でも地下を判定する。"""
        roads = pd.DataFrame(
            {"highway": ["primary", "primary"], "z_order": np.array([3, -1], dtype=np.int64)}
        )
        labels = target.classify_roads(roads)
        assert list(labels) == ["幹線道路", target.OTHER_ROAD_CLASS.label]


class TestMercatorWindow:
    """拡大図の窓の計算を検証する。"""

    def test_window_is_square_and_centered(self) -> None:
        """窓は中心を挟む正方形になる。"""
        x_min, y_min, x_max, y_max = target.mercator_window(CENTER_LON, CENTER_LAT, 1500.0)
        assert x_max - x_min == pytest.approx(y_max - y_min)
        center = target.xyz_tiles.lonlat_to_mercator(CENTER_LON, CENTER_LAT)
        assert (x_min + x_max) / 2.0 == pytest.approx(center[0])
        assert (y_min + y_max) / 2.0 == pytest.approx(center[1])

    def test_window_side_is_ground_length(self) -> None:
        """窓の一辺は、地上の長さで指定した値（1.5 km）になる。"""
        x_min, y_min, x_max, y_max = target.mercator_window(CENTER_LON, CENTER_LAT, 1500.0)
        to_lonlat = target.xyz_tiles.mercator_to_lonlat
        west = to_lonlat(x_min, (y_min + y_max) / 2.0)
        east = to_lonlat(x_max, (y_min + y_max) / 2.0)
        _, _, distance = Geod(ellps="WGS84").inv(west[0], west[1], east[0], east[1])
        assert distance == pytest.approx(1500.0, rel=0.005)

    def test_rejects_non_positive_size(self) -> None:
        """一辺が 0 以下なら止める。"""
        with pytest.raises(ValueError, match="正の値"):
            target.mercator_window(CENTER_LON, CENTER_LAT, 0.0)

    def test_scalebar_span_matches_window(self) -> None:
        """スケールバーの座標長は、窓と同じ縮尺の伸びで補正する。"""
        x_min, _, x_max, _ = target.mercator_window(CENTER_LON, CENTER_LAT, 1500.0)
        span = target.scalebar_span(CENTER_LAT, 500.0)
        assert span == pytest.approx((x_max - x_min) / 3.0)


class TestReadWindow:
    """窓の範囲の読み込みと切り抜きを検証する。"""

    def test_clips_and_reprojects(self, tmp_path: Path) -> None:
        """EPSG:4326 の線を EPSG:3857 に変換し、窓の外を切り落とす。"""
        window = target.mercator_window(CENTER_LON, CENTER_LAT, 1500.0)
        inside = LineString([(CENTER_LON - 0.001, CENTER_LAT), (CENTER_LON + 0.001, CENTER_LAT)])
        crossing = LineString([(CENTER_LON, CENTER_LAT), (CENTER_LON + 0.05, CENTER_LAT)])
        outside = LineString([(CENTER_LON + 0.1, CENTER_LAT), (CENTER_LON + 0.2, CENTER_LAT)])
        path = tmp_path / "roads.gpkg"
        gpd.GeoDataFrame(
            {"highway": ["primary", "service", "residential"]},
            geometry=[inside, crossing, outside],
            crs="EPSG:4326",
        ).to_file(path, layer="roads")

        result = target.read_window(path, "roads", window)
        assert result.crs.to_epsg() == 3857
        assert sorted(result["highway"]) == ["primary", "service"]
        x_min, y_min, x_max, y_max = result.total_bounds
        assert x_min >= window[0] - 1e-6
        assert x_max <= window[2] + 1e-6

    def test_reads_projected_grid(self, tmp_path: Path) -> None:
        """EPSG:5897 のセルも窓の範囲だけを読み、EPSG:3857 で返す。"""
        window = target.mercator_window(CENTER_LON, CENTER_LAT, 300.0)
        center = gpd.GeoSeries.from_xy([CENTER_LON], [CENTER_LAT], crs="EPSG:4326").to_crs(5897)
        cx, cy = float(center.x.iloc[0]), float(center.y.iloc[0])
        cells = [box(cx + dx, cy, cx + dx + 30.0, cy + 30.0) for dx in (0.0, 30.0, 3000.0)]
        path = tmp_path / "grid.gpkg"
        gpd.GeoDataFrame({"cell_id": [1, 2, 3]}, geometry=cells, crs="EPSG:5897").to_file(
            path, layer="grid_30m"
        )

        result = target.read_window(path, "grid_30m", window)
        assert result.crs.to_epsg() == 3857
        assert sorted(result["cell_id"]) == [1, 2]

    def test_missing_file(self, tmp_path: Path) -> None:
        """ファイルが無ければ、パスを示して止める。"""
        with pytest.raises(FileNotFoundError, match="入力ファイル"):
            target.read_window(tmp_path / "none.gpkg", "roads", (0.0, 0.0, 1.0, 1.0))


class TestHeightClasses:
    """建物の推定高さの段階を検証する。"""

    def test_breaks_go_to_upper_class(self) -> None:
        """区切りの値は上の段階に入り、欠損は -1 になる。"""
        index = target.height_class_index([0.5, 3.99, 4.0, 12.0, 39.9, 40.0, 169.0, np.nan])
        assert list(index) == [0, 0, 1, 3, 4, 5, 5, -1]

    def test_labels_and_colors_match_class_count(self) -> None:
        """凡例の文字列と色の数は段階の数（区切り + 1）と一致する。"""
        count = len(target.HEIGHT_BREAKS_M) + 1
        labels = target.height_class_labels()
        assert len(labels) == count
        assert len(target.height_class_colors()) == count
        assert labels[0] == "4 m 未満"
        assert labels[1] == "4〜8 m"
        assert labels[-1] == "40 m 以上"


class TestFigureLayout:
    """図の配置を検証する。"""

    def test_panels_are_square_and_inside_figure(self) -> None:
        """拡大図は図の中に収まる正方形で、横に並ぶ。"""
        layout = target.figure_layout(2)
        width_inch, height_inch = layout.size_inch
        assert width_inch == pytest.approx(target.FIGURE_WIDTH_MM / target.MM_PER_INCH)
        for left, bottom, width, height in (*layout.panels, layout.locator):
            assert width * width_inch == pytest.approx(height * height_inch)
            assert 0.0 <= left and left + width <= 1.0
            assert 0.0 <= bottom and bottom + height <= 1.0
        assert layout.panels[0][0] + layout.panels[0][2] < layout.panels[1][0]

    def test_rejects_no_panel(self) -> None:
        """拡大図が 0 枚なら止める。"""
        with pytest.raises(ValueError, match="1 枚以上"):
            target.figure_layout(0)


def _synthetic_layers(area: object) -> object:
    """拡大図 1 枚分の小さな合成データ（EPSG:3857）を作る。"""
    window = target.mercator_window(area.lon, area.lat, target.WINDOW_SIZE_M)
    cx, cy = (window[0] + window[2]) / 2.0, (window[1] + window[3]) / 2.0
    buildings = gpd.GeoDataFrame(
        {"height": [3.0, 15.0, np.nan]},
        geometry=[box(cx + i * 40.0, cy, cx + i * 40.0 + 20.0, cy + 20.0) for i in range(3)],
        crs=target.MAP_CRS,
    )
    roads = gpd.GeoDataFrame(
        {"highway": ["primary", "residential", "service", "footway"], "z_order": [0, 0, 0, 0]},
        geometry=[
            LineString([(cx - 300.0, cy + i * 50.0), (cx + 300.0, cy + i * 50.0)]) for i in range(4)
        ],
        crs=target.MAP_CRS,
    )
    grid = gpd.GeoDataFrame(
        geometry=[box(cx, cy, cx + 30.0, cy + 30.0), box(cx + 30.0, cy, cx + 60.0, cy + 30.0)],
        crs=target.MAP_CRS,
    )
    return target.AreaLayers(buildings=buildings, roads=roads, grid=grid)


class TestBuildFigure:
    """合成データでの作図を検証する。"""

    def test_writes_png(self, tmp_path: Path) -> None:
        """2 枚の拡大図・位置図・凡例を描いた PNG を書き出し、窓ごとに画像を取得する。"""
        areas = target.ZOOM_AREAS
        layers = [_synthetic_layers(area) for area in areas]
        x_min, y_min, x_max, y_max = target.mercator_window(
            areas[0].lon, areas[0].lat, target.WINDOW_SIZE_M
        )
        roi = gpd.GeoDataFrame(
            geometry=[box(x_min - 5e4, y_min - 5e4, x_max + 5e4, y_max + 5e4)], crs=target.MAP_CRS
        )
        requested: list[tuple[float, ...]] = []

        def fake_fetch(window: tuple[float, float, float, float]) -> tuple:
            """単色の画像を、窓をそのまま範囲として返す。"""
            requested.append(tuple(window))
            return Image.new("RGB", (16, 16), (60, 90, 60)), tuple(window)

        output = target.build_figure(tmp_path / "zoom.png", layers, roi, fake_fetch, dpi=60)
        assert output.exists()
        assert len(requested) == len(areas)
        with Image.open(output) as image:
            width_inch, height_inch = target.figure_layout(len(areas)).size_inch
            assert image.size[0] == pytest.approx(width_inch * 60, abs=1)
            assert image.size[1] == pytest.approx(height_inch * 60, abs=1)

    def test_rejects_mismatched_layers(self, tmp_path: Path) -> None:
        """地物の数と場所の数が違えば止める。"""
        with pytest.raises(ValueError, match="場所の数"):
            target.build_figure(tmp_path / "zoom.png", [], gpd.GeoDataFrame(), lambda w: None)


class TestParseArguments:
    """引数の解釈を検証する。"""

    def test_defaults(self) -> None:
        """既定の出力先は thesis/figures/、解像度は 300 dpi。"""
        args = target.parse_arguments([])
        assert args.output == Path("thesis") / "figures" / "roads_buildings_zoom.png"
        assert args.dpi == 300

    def test_data_root(self) -> None:
        """入力の基準のチェックアウトを指定できる。"""
        args = target.parse_arguments(["--data-root", "elsewhere"])
        assert args.data_root == Path("elsewhere")


def test_attribution_names_google_and_providers() -> None:
    """衛星画像の出典は、Google と画像の提供元を含む。"""
    attribution = target.GOOGLE_SATELLITE.attribution
    assert "Google" in attribution
    assert "Maxar Technologies" in attribution
    assert math.isclose(target.WINDOW_SIZE_M, 1500.0)
