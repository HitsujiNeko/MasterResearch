"""compare_dem_to_spot_heights.py（DEM と標高点の比較）のテスト。

実データと同じ形の小さな合成データ（CRS なしの merge_DH.gpkg と EPSG:4326 の DEM）で確かめる。
"""

from __future__ import annotations

import json
import math
from functools import partial
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject
from shapely.geometry import LineString, Point

from src.analysis import compare_dem_to_spot_heights as target
from tests.helpers_survey_gis import write_survey_gpkg

# 合成の標高点を置く基準の位置（EPSG:5897）
BASE_X = 585_000.0
BASE_Y = 2_326_000.0
NODATA = -9999.0


def _circle(x: float, y: float, radius: float = 0.4) -> LineString:
    """実データと同じ、閉じた線で表した円を作る。"""
    angles = np.linspace(0.0, 2 * np.pi, 73)
    return LineString(np.column_stack([x + radius * np.cos(angles), y + radius * np.sin(angles)]))


def _layer(rows: list[tuple[int, int, str | None, object]]) -> gpd.GeoDataFrame:
    """（Level, Type, Text, ジオメトリ）の並びから DH レイヤを作る。"""
    levels, types, texts, geometries = zip(*rows, strict=True)
    return gpd.GeoDataFrame(
        {"Level": levels, "Type": types, "Text": texts}, geometry=list(geometries), crs=None
    )


def _points(*coordinates: tuple[float, ...], columns: str = "xy") -> pd.DataFrame:
    """座標の並びから点の表を作る。"""
    names = ["x", "y", "height"] if columns == "xyh" else ["x", "y"]
    return pd.DataFrame(list(coordinates), columns=names)


def _survey_grid(values: np.ndarray, pixel_size: float = 10.0) -> target.RasterGrid:
    """左上の角を基準の位置に置いた、EPSG:5897 のラスタを作る。"""
    return target.RasterGrid(
        np.asarray(values, dtype=np.float64),
        from_origin(BASE_X, BASE_Y, pixel_size, pixel_size),
        target.SURVEY_CRS,
    )


class TestParseHeightText:
    """parse_height_text のテスト。"""

    def test_accepts_comma_and_dot(self) -> None:
        """小数点がカンマでもドットでも、小数 1 桁でも数値にする。"""
        result = target.parse_height_text(pd.Series(["6,46", "7.30", "6,2", " 10,86 "]))

        assert result.tolist() == pytest.approx([6.46, 7.30, 6.2, 10.86])

    @pytest.mark.parametrize("text", ["", "abc", None, "1,2,3", "inf"])
    def test_rejects_non_numeric_text(self, text: str | None) -> None:
        """数値にできない注記は、黙って捨てずに例外にする。"""
        with pytest.raises(ValueError, match="標高値にできない注記が 1 件"):
            target.parse_height_text(pd.Series(["6,46", text]))


class TestExtract:
    """extract_notes・extract_circle_centers のテスト。"""

    def test_uses_only_target_level_and_type(self) -> None:
        """ほかの Level・Type の注記と線を混ぜない。"""
        layer = _layer(
            [
                (8, 17, "6,46", Point(2.0, 0.0)),
                (9, 17, "9,57", Point(3.0, 0.0)),
                (30, 17, "3,0", Point(4.0, 0.0)),
                (8, 15, None, _circle(50.0, 0.0)),
                (7, 15, None, _circle(10.0, 20.0)),
                (7, 16, None, LineString([(0, 0), (0.01, 0)])),
                (7, 17, "5,22", Point(5.0, 0.0)),
            ]
        )

        notes = target.extract_notes(layer)
        centers = target.extract_circle_centers(layer)

        assert notes.to_numpy().tolist() == [[2.0, 0.0, 6.46]]
        assert centers.to_numpy() == pytest.approx(np.array([[10.0, 20.0]]))


class TestDropDuplicatePoints:
    """drop_duplicate_points のテスト。"""

    def test_removes_same_position_and_value(self) -> None:
        """cm 単位で同じ座標・同じ値の点だけを 1 件にまとめる。"""
        points = _points(
            (1.001, 2.0, 5.0),
            (1.002, 2.0, 5.0),
            (1.001, 2.0, 5.1),
            (1.02, 2.0, 5.0),
            columns="xyh",
        )

        result = target.drop_duplicate_points(points, ["height"])

        assert result.to_numpy().tolist() == [
            [1.001, 2.0, 5.0],
            [1.001, 2.0, 5.1],
            [1.02, 2.0, 5.0],
        ]
        assert result.index.tolist() == [0, 1, 2]


class TestPairNotesWithCircles:
    """pair_notes_with_circles のテスト。"""

    def test_keeps_only_mutual_nearest_pairs(self) -> None:
        """1 つの円に 2 つの注記が近いとき、円から見て近い方の注記だけを使う。"""
        notes = _points((2.0, 0.0, 6.0), (5.0, 0.0, 7.0), columns="xyh")
        circles = _points((0.0, 0.0))

        pairs, counts = target.pair_notes_with_circles(notes, circles, 15.0)

        assert pairs["height"].tolist() == [6.0]
        assert pairs.loc[0, ["circle_x", "note_x", "distance"]].tolist() == [0.0, 2.0, 2.0]
        assert counts == {
            "mutual_nearest_pairs": 1,
            "pairs_over_max_distance": 0,
            "used_pairs": 1,
        }

    def test_distance_limit_is_inclusive(self) -> None:
        """上限ちょうどの組は使い、上限を超えた組は除いて数える。"""
        notes = _points((15.0, 0.0, 6.0), (1015.01, 0.0, 7.0), columns="xyh")
        circles = _points((0.0, 0.0), (1000.0, 0.0))

        pairs, counts = target.pair_notes_with_circles(notes, circles, 15.0)

        assert pairs["height"].tolist() == [6.0]
        assert counts["mutual_nearest_pairs"] == 2
        assert counts["pairs_over_max_distance"] == 1

    def test_raises_without_pairs(self) -> None:
        """注記・円が無い場合と、組が残らない場合は例外にする。"""
        notes = _points((100.0, 0.0, 6.0), columns="xyh")
        circles = _points((0.0, 0.0))

        with pytest.raises(ValueError, match="組がありません"):
            target.pair_notes_with_circles(notes, circles, 15.0)
        with pytest.raises(ValueError, match="円（0 件）"):
            target.pair_notes_with_circles(notes, circles.iloc[:0], 15.0)


def test_build_spot_heights_counts_each_step() -> None:
    """重複した注記と円を除いてから対応づけ、除いた件数を記録する。"""
    layer = _layer(
        [
            (8, 17, "6,46", Point(2.0, 0.0)),
            (8, 17, "6,46", Point(2.0, 0.0)),
            (7, 15, None, _circle(0.0, 0.0)),
            (7, 15, None, _circle(0.0, 0.0)),
            (8, 17, "7,00", Point(103.0, 0.0)),
            (7, 15, None, _circle(100.0, 0.0)),
            (8, 17, "8,00", Point(540.0, 0.0)),
            (7, 15, None, _circle(500.0, 0.0)),
        ]
    )

    pairs, record = target.build_spot_heights(layer, 15.0)

    assert pairs["height"].tolist() == [6.46, 7.0]
    assert pairs["circle_x"].tolist() == pytest.approx([0.0, 100.0])
    assert record["notes"] == 4
    assert record["duplicate_notes_removed"] == 1
    assert record["circles"] == 4
    assert record["duplicate_circles_removed"] == 1
    assert record["pairs_over_max_distance"] == 1
    assert record["used_pairs"] == 2
    assert record["pair_distance_m"]["max"] == pytest.approx(3.0)


class TestSampleRaster:
    """sample_raster のテスト。"""

    def test_bilinear_matches_hand_calculation(self) -> None:
        """双線形補間の値が、4 画素の中心からの手計算と一致する。"""
        grid = _survey_grid(np.array([[1.0, 2.0], [3.0, 5.0]]))
        # 左上の画素の中心から、東へ 1/4 画素・南へ 1/2 画素
        x = np.array([BASE_X + 5.0 + 2.5])
        y = np.array([BASE_Y - 5.0 - 5.0])

        result = target.sample_raster(grid, x, y, "bilinear")

        upper = 1.0 * 0.75 + 2.0 * 0.25
        lower = 3.0 * 0.75 + 5.0 * 0.25
        assert result[0] == pytest.approx((upper + lower) / 2)

    def test_nearest_returns_value_of_containing_pixel(self) -> None:
        """最近傍は、点を含む画素の値を返す。"""
        grid = _survey_grid(np.array([[1.0, 2.0], [3.0, 5.0]]))

        result = target.sample_raster(
            grid,
            np.array([BASE_X + 9.0, BASE_X + 11.0]),
            np.array([BASE_Y - 9.0, BASE_Y - 11.0]),
            "nearest",
        )

        assert result.tolist() == [1.0, 5.0]

    def test_nearest_reads_outer_half_of_edge_pixels(self) -> None:
        """最近傍は、外周の画素の外側の半分も読み、ラスタの外は NaN にする。"""
        grid = _survey_grid(np.array([[1.0, 2.0], [3.0, 5.0]]))

        result = target.sample_raster(
            grid,
            np.array([BASE_X + 1.0, BASE_X + 19.0, BASE_X - 1.0, BASE_X + 21.0]),
            np.array([BASE_Y - 1.0, BASE_Y - 19.0, BASE_Y - 5.0, BASE_Y - 5.0]),
            "nearest",
        )

        assert result[:2].tolist() == [1.0, 5.0]
        assert np.isnan(result[2:]).all()

    def test_bilinear_gives_nan_in_outer_half_of_edge_pixels(self) -> None:
        """双線形補間は、4 画素がそろわない外周の画素の外側の半分では NaN にする。"""
        grid = _survey_grid(np.array([[1.0, 2.0], [3.0, 5.0]]))

        result = target.sample_raster(
            grid, np.array([BASE_X + 1.0]), np.array([BASE_Y - 1.0]), "bilinear"
        )

        assert np.isnan(result[0])

    def test_outside_and_nodata_give_nan(self) -> None:
        """範囲の外と、補間に使う画素に欠損を含む点は NaN になる。"""
        grid = _survey_grid(np.array([[1.0, 2.0, 2.0], [3.0, np.nan, 2.0], [3.0, 3.0, 2.0]]))

        result = target.sample_raster(
            grid,
            np.array([BASE_X + 500.0, BASE_X + 10.0, BASE_X + 5.0]),
            np.array([BASE_Y - 5.0, BASE_Y - 10.0, BASE_Y - 5.0]),
            "bilinear",
        )

        assert np.isnan(result[:2]).all()

    def test_transforms_points_to_raster_crs(self) -> None:
        """EPSG:5897 の点を EPSG:4326 のラスタの位置に直して読む。"""
        longitude, latitude = Transformer.from_crs(
            target.SURVEY_CRS, "EPSG:4326", always_xy=True
        ).transform(BASE_X, BASE_Y)
        size = 0.00027
        values = np.arange(25.0).reshape(5, 5)
        # 点が 3 行目・3 列目の画素の中心に来るように置く
        grid = target.RasterGrid(
            values,
            from_origin(longitude - 2.5 * size, latitude + 2.5 * size, size, size),
            "EPSG:4326",
        )

        result = target.sample_raster(grid, np.array([BASE_X]), np.array([BASE_Y]), "bilinear")

        assert result[0] == pytest.approx(values[2, 2], abs=1e-6)

    def test_bilinear_matches_gdal(self) -> None:
        """双線形補間の値が、GDAL（rasterio の reproject）で読んだ値と一致する。"""
        rng = np.random.default_rng(42)
        values = rng.uniform(0.0, 20.0, size=(20, 20)).astype(np.float32)
        grid = _survey_grid(values)
        # 元の格子から半端にずらした、同じ画素の大きさの格子で読み直す
        shifted = from_origin(BASE_X + 43.0, BASE_Y - 37.0, 10.0, 10.0)
        expected = np.zeros((8, 8), dtype=np.float32)
        reproject(
            values,
            expected,
            src_transform=grid.transform,
            src_crs=grid.crs,
            dst_transform=shifted,
            dst_crs=grid.crs,
            resampling=Resampling.bilinear,
        )
        columns, rows = np.meshgrid(np.arange(8) + 0.5, np.arange(8) + 0.5)
        x, y = shifted * (columns.ravel(), rows.ravel())

        result = target.sample_raster(grid, x, y, "bilinear")

        assert result == pytest.approx(expected.ravel(), abs=1e-5)


def _write_raster(
    path: Path, values: np.ndarray, transform: rasterio.Affine, crs: str | None
) -> None:
    """1 バンドの float32 の GeoTIFF を書く。"""
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=values.shape[0],
        width=values.shape[1],
        count=1,
        dtype="float32",
        crs=crs,
        transform=transform,
        nodata=NODATA,
    ) as destination:
        destination.write(values.astype(np.float32), 1)


class TestReadRasterGrid:
    """read_raster_grid のテスト。"""

    def test_nodata_becomes_nan(self, tmp_path: Path) -> None:
        """ファイルの nodata を NaN にして読む。"""
        path = tmp_path / "dem.tif"
        transform = from_origin(BASE_X, BASE_Y, 10.0, 10.0)
        _write_raster(path, np.array([[1.0, NODATA]]), transform, target.SURVEY_CRS)

        grid = target.read_raster_grid(path)

        assert grid.values[0, 0] == 1.0
        assert np.isnan(grid.values[0, 1])

    @pytest.mark.filterwarnings("ignore::rasterio.errors.NotGeoreferencedWarning")
    def test_raises_without_crs(self, tmp_path: Path) -> None:
        """CRS の無いラスタは、位置を決められないため例外にする。"""
        path = tmp_path / "dem.tif"
        _write_raster(path, np.ones((2, 2)), from_origin(BASE_X, BASE_Y, 10.0, 10.0), None)

        with pytest.raises(ValueError, match="CRS が未定義"):
            target.read_raster_grid(path)


def test_difference_statistics_are_dem_minus_spot() -> None:
    """差は DEM − 標高点で、DEM の方が高いと正になる（手計算の値と一致する）。"""
    result = target.calculate_difference_statistics(
        dem=np.array([8.0, 9.0, 9.0]), spot=np.array([6.0, 5.0, 9.0])
    )

    # 差は 2・4・0
    assert result["mean_difference"] == pytest.approx(2.0)
    assert result["median_difference"] == pytest.approx(2.0)
    assert result["mae"] == pytest.approx(2.0)
    assert result["rmse"] == pytest.approx(math.sqrt(20 / 3))
    assert result["std_difference"] == pytest.approx(math.sqrt(8 / 3))
    assert result["min_difference"] == 0.0
    assert result["max_difference"] == 4.0
    assert result["p05_difference"] == pytest.approx(0.2)
    assert result["p95_difference"] == pytest.approx(3.8)


class TestCompareAtPoints:
    """compare_at_points のテスト。"""

    def test_uses_points_valid_in_all_dems(self) -> None:
        """どれか 1 つの DEM で値が無い点は、すべての DEM の統計から除く。"""
        grids = {
            "a": _survey_grid(np.array([[10.0, 20.0, 30.0]])),
            "b": _survey_grid(np.array([[11.0, 22.0, np.nan]])),
        }
        x = BASE_X + np.array([5.0, 15.0, 25.0])
        y = np.full(3, BASE_Y - 5.0)

        result = target.compare_at_points(grids, np.array([1.0, 2.0, 3.0]), x, y, "nearest")

        assert result["candidate_point_count"] == 3
        assert result["point_count"] == 2
        assert result["points_without_value"] == {"a": 0, "b": 1}
        assert result["dems"]["a"]["mean_difference"] == pytest.approx(13.5)
        assert result["spot_height"]["max"] == 2.0

    def test_raises_without_common_points(self) -> None:
        """すべての DEM で値がある点が無ければ例外にする。"""
        grids = {"a": _survey_grid(np.array([[np.nan]]))}

        with pytest.raises(ValueError, match="値が得られた標高点がありません"):
            target.compare_at_points(
                grids, np.array([1.0]), np.array([BASE_X + 5]), np.array([BASE_Y - 5]), "nearest"
            )


def test_horizontal_shift_finds_known_offset() -> None:
    """東へ 30 m ずらした DEM では、東へ 30 m ずらした位置で相関が最大になる。"""
    rng = np.random.default_rng(42)
    surface = rng.uniform(0.0, 10.0, size=(40, 40))
    # 画素 30 m の DEM。標高点は、東隣の画素の値を持つ
    grid = _survey_grid(surface, pixel_size=30.0)
    columns, rows = np.meshgrid(np.arange(5, 30), np.arange(5, 30))
    spots = pd.DataFrame(
        {
            "height": surface[rows.ravel(), columns.ravel() + 1],
            "circle_x": BASE_X + (columns.ravel() + 0.5) * 30.0,
            "circle_y": BASE_Y - (rows.ravel() + 0.5) * 30.0,
        }
    )

    result = target.check_horizontal_shift({"a": grid}, spots)

    assert (result["a"]["best"]["east_m"], result["a"]["best"]["north_m"]) == (30.0, 0.0)
    assert result["a"]["best"]["correlation"] == pytest.approx(1.0)
    assert len(result["a"]["all"]) == 25


def test_horizontal_shift_records_positions_without_points() -> None:
    """全点が DEM の外に出るずれは相関なしとして残し、残りのずれから最大を選ぶ。"""
    rng = np.random.default_rng(42)
    surface = rng.uniform(0.0, 10.0, size=(5, 5))
    grid = _survey_grid(surface)
    spots = pd.DataFrame(
        {
            "height": [surface[2, 1], surface[2, 2], surface[2, 3]],
            "circle_x": BASE_X + np.array([15.0, 25.0, 35.0]),
            "circle_y": np.full(3, BASE_Y - 25.0),
        }
    )

    result = target.check_horizontal_shift({"a": grid}, spots)["a"]

    assert len(result["all"]) == 25
    assert result["all"][0] == {"east_m": -60.0, "north_m": -60.0, "correlation": None}
    assert (result["best"]["east_m"], result["best"]["north_m"]) == (0.0, 0.0)


@pytest.mark.filterwarnings("ignore::scipy.stats.ConstantInputWarning")
def test_horizontal_shift_has_no_best_without_correlation() -> None:
    """どのずれでも相関を定義できないときは、最大のずれを None にする。"""
    grid = _survey_grid(np.random.default_rng(42).uniform(0.0, 10.0, size=(40, 40)))
    spots = pd.DataFrame(
        {
            "height": [5.0, 5.0, 5.0],
            "circle_x": BASE_X + np.array([150.0, 200.0, 250.0]),
            "circle_y": np.full(3, BASE_Y - 200.0),
        }
    )

    result = target.check_horizontal_shift({"a": grid}, spots)["a"]

    assert result["best"] is None
    assert len(result["all"]) == 25


@pytest.fixture
def comparison_inputs(tmp_path: Path) -> dict[str, object]:
    """4 点の標高点と、一定の高さの差を持つ 2 種の DEM・範囲の DEM を置いた入力。"""
    offsets = [0.0, 300.0, 600.0, 900.0]
    rows: list[tuple[int, int, str | None, object]] = []
    for index, offset in enumerate(offsets):
        rows.append((8, 17, f"{5 + index},50", Point(BASE_X + offset + 2, BASE_Y)))
        rows.append((7, 15, None, _circle(BASE_X + offset, BASE_Y)))
    spot_path = tmp_path / "merge_DH.gpkg"
    write_survey_gpkg(spot_path, _layer(rows))

    to_wgs84 = Transformer.from_crs(target.SURVEY_CRS, "EPSG:4326", always_xy=True)
    west, north = to_wgs84.transform(BASE_X - 600, BASE_Y + 600)
    transform = from_origin(west, north, 0.00027, 0.00027)
    sources = []
    for key, height, datum in (("fabdem", 10.0, "EGM2008"), ("nasadem", 8.0, "EGM96")):
        path = tmp_path / f"{key}.tif"
        _write_raster(path, np.full((80, 80), height), transform, "EPSG:4326")
        sources.append(target.DemSource(key, path, datum))

    # 範囲の DEM は西側の 2 点だけを含む
    extent_path = tmp_path / "bshorizon.tif"
    _write_raster(
        extent_path,
        np.ones((10, 45)),
        from_origin(BASE_X - 50, BASE_Y + 50, 10.0, 10.0),
        target.SURVEY_CRS,
    )
    return {
        "spot_height_path": spot_path,
        "bshorizon_path": extent_path,
        "summary_path": tmp_path / "out" / "summary.json",
        "dem_sources": tuple(sources),
    }


# DEM を一定の値にしているため、scipy が相関の計算で警告を出す（相関はここでは確かめない）
@pytest.mark.filterwarnings("ignore::scipy.stats.NearConstantInputWarning")
class TestRunComparison:
    """run_comparison のテスト。"""

    def test_writes_summary_with_all_conditions(self, comparison_inputs: dict) -> None:
        """4 つの条件・点の数・高さの基準・来歴を JSON に残す。"""
        target.run_comparison(**comparison_inputs)

        summary = json.loads(comparison_inputs["summary_path"].read_text(encoding="utf-8"))
        conditions = summary["conditions"]
        assert set(conditions) == {"circle_center", "note_position", "bshorizon_extent", "nearest"}
        assert conditions["circle_center"]["point_count"] == 4
        assert conditions["bshorizon_extent"]["point_count"] == 2
        # 標高点の平均は 7.0 m
        fabdem = conditions["circle_center"]["dems"]["fabdem"]
        assert fabdem["mean_difference"] == pytest.approx(3.0)
        assert fabdem["mae"] == pytest.approx(3.0)
        assert summary["dem_sources"]["nasadem"]["vertical_datum"] == "EGM96"
        assert summary["parameters"]["note_type"] == target.NOTE_TYPE
        assert len(summary["provenance"]["inputs"]) == 4

    def test_datum_offset_applies_only_to_egm2008(self, comparison_inputs: dict) -> None:
        """目安の補正は EGM2008 の DEM だけに行い、差を小さくし、標準偏差は変えない。"""
        summary = target.run_comparison(**comparison_inputs, datum_offset=0.7)

        adjusted = summary["datum_adjusted_reference"]
        before = summary["conditions"]["circle_center"]["dems"]["fabdem"]
        assert set(adjusted["dems"]) == {"fabdem"}
        assert adjusted["dems"]["fabdem"]["mean_difference"] == pytest.approx(
            before["mean_difference"] - 0.7
        )
        assert adjusted["dems"]["fabdem"]["std_difference"] == pytest.approx(
            before["std_difference"]
        )

    def test_offset_source_follows_datum_offset(self, comparison_inputs: dict) -> None:
        """既定値のときだけ既定値の出典を残し、別の値では出典が別であることを残す。"""
        default = target.run_comparison(**comparison_inputs)
        changed = target.run_comparison(**comparison_inputs, datum_offset=0.7)

        key = "offset_source"
        assert default["datum_adjusted_reference"][key] == target.DATUM_OFFSET_SOURCE
        assert changed["datum_adjusted_reference"][key] == target.CUSTOM_DATUM_OFFSET_SOURCE

    def test_missing_input_raises(self, comparison_inputs: dict, tmp_path: Path) -> None:
        """入力が無いときは、出力を作らずに例外にする。"""
        comparison_inputs["spot_height_path"] = tmp_path / "missing.gpkg"

        with pytest.raises(FileNotFoundError):
            target.run_comparison(**comparison_inputs)
        assert not comparison_inputs["summary_path"].exists()

    def test_main_prints_result_tables(
        self,
        comparison_inputs: dict,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """コマンドライン引数を渡して実行し、条件ごとの表を出して JSON を保存する。"""
        # 比較する DEM は引数で選べないため、テスト用の DEM に差し替える
        run = partial(target.run_comparison, dem_sources=comparison_inputs["dem_sources"])
        monkeypatch.setattr(target, "run_comparison", run)
        arguments = ["--datum-offset", "0.5"]
        for name in ("spot_height_path", "bshorizon_path", "summary_path"):
            arguments += [f"--{name.replace('_', '-')}", str(comparison_inputs[name])]

        target.main(arguments)

        output = capsys.readouterr().out
        for expected in ("[circle_center]", "[bshorizon_extent]", "std_difference", "fabdem"):
            assert expected in output
        summary = json.loads(comparison_inputs["summary_path"].read_text(encoding="utf-8"))
        assert summary["datum_adjusted_reference"]["offset_added_to_spot_heights_m"] == 0.5


def test_parse_arguments_defaults() -> None:
    """引数を省いたときは、定数の既定値を使う。"""
    args = target.parse_arguments([])

    assert args.max_pair_distance == target.DEFAULT_MAX_PAIR_DISTANCE_M
    assert args.datum_offset == target.DEFAULT_DATUM_OFFSET_M
    assert args.summary_path == target.DEFAULT_SUMMARY_PATH
