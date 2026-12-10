"""`water_comparison` のテスト。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from src.analysis.urban_params.canonical_grid import make_cell_id
from src.common import water_comparison
from tests.helpers_water_comparison import (
    ANALYSIS_CRS,
    BASE_COL,
    BASE_ROW,
    _cells_two_by_two,
    _two_by_two_spec,
)


class TestLookups:
    """引き当て表のテスト。"""

    def test_binary_lookup_maps_water_other_and_invalid(self) -> None:
        """水域・非水域・どちらでもない値がそれぞれ 1・2・0 になる。"""
        lookup = water_comparison.build_binary_lookup([2], [1])

        assert lookup.tolist() == [0, water_comparison.BINARY_OTHER, water_comparison.BINARY_WATER]

    def test_binary_lookup_rejects_overlap(self) -> None:
        """同じ値を水域と非水域の両方に入れると停止する。"""
        with pytest.raises(ValueError, match="両方に含まれる"):
            water_comparison.build_binary_lookup([1, 2], [2, 3])

    def test_occurrence_lookup_is_inclusive_at_threshold(self) -> None:
        """閾値ちょうどの出現頻度は水域、1 つ下は非水域。"""
        lookup = water_comparison.build_occurrence_lookup(50)

        assert lookup[50] == water_comparison.BINARY_WATER
        assert lookup[49] == water_comparison.BINARY_OTHER
        assert lookup[100] == water_comparison.BINARY_WATER
        assert lookup[0] == water_comparison.BINARY_OTHER

    @pytest.mark.parametrize("threshold", [0, 101])
    def test_occurrence_lookup_rejects_out_of_range(self, threshold: int) -> None:
        """0 以下（全画素が水域）や 100 超の閾値は拒否する。"""
        with pytest.raises(ValueError, match="1〜100"):
            water_comparison.build_occurrence_lookup(threshold)


class TestWatchPaths:
    """来歴の追加監視パスのテスト。"""

    def test_watch_paths_exist(self) -> None:
        """追加監視パスはすべて実在するファイルを指す（打ち間違いで監視が空振りしない）。"""
        from src.common.config import PROJECT_ROOT

        missing = [
            path for path in water_comparison.WATCH_PATHS if not (PROJECT_ROOT / path).is_file()
        ]

        assert missing == []


class TestBinarize:
    """二値化のテスト。"""

    def test_fraction_threshold_and_valid_ratio(self) -> None:
        """面積率 0.5 ちょうどは水域。有効画素率 0.5 未満・NaN は無効。"""
        fraction = np.array([0.5, 0.49, 1.0, np.nan, 0.9])
        valid_ratio = np.array([1.0, 1.0, 0.4, 0.0, 0.5])

        water, valid = water_comparison.binarize_fraction(fraction, valid_ratio)

        assert valid.tolist() == [True, True, False, False, True]
        assert water.tolist() == [True, False, False, False, True]


class TestGridAndAggregation:
    """正準グリッドの復元と、合成ラスタからの集約のテスト。"""

    def test_grid_orientation(self) -> None:
        """北側の row が配列の上の行に来る。"""
        canonical_spec = _two_by_two_spec()
        grid_spec, flat_indices = water_comparison.locate_cells(_cells_two_by_two(), canonical_spec)

        assert (canonical_spec.n_rows, canonical_spec.n_cols) == (2, 2)
        assert grid_spec.coarse_shape == (2, 2)
        assert flat_indices.tolist() == [0, 1, 2, 3]
        # 左上の座標は北西セルの左上隅
        assert grid_spec.coarse_transform.c == pytest.approx(BASE_COL * 30.0)
        assert grid_spec.coarse_transform.f == pytest.approx((BASE_ROW + 2) * 30.0)

    def test_rejects_cells_outside_grid(self) -> None:
        """グリッドの範囲外の cell_id があれば停止する（データセットとの取り違え）。"""
        cells = np.append(_cells_two_by_two(), make_cell_id(BASE_ROW + 5, BASE_COL))

        with pytest.raises(ValueError, match="範囲外を指す cell_id"):
            water_comparison.locate_cells(cells, _two_by_two_spec())

    def test_aggregates_occurrence_into_cells(self, tmp_path: Path) -> None:
        """10m 格子のラスタを集約すると、北西セルの水域率が 1、南東は 1/9 になる。"""
        canonical_spec = _two_by_two_spec()
        grid_spec, flat_indices = water_comparison.locate_cells(_cells_two_by_two(), canonical_spec)
        occurrence = np.zeros((6, 6), dtype=np.uint8)
        occurrence[0:3, 0:3] = 80  # 北西セル全体
        occurrence[5, 5] = 60  # 南東セルの 1 画素
        occurrence[0, 3] = 255  # 北東セルの 1 画素を無効値に
        raster_path = tmp_path / "occ.tif"
        with rasterio.open(
            raster_path,
            "w",
            driver="GTiff",
            height=6,
            width=6,
            count=1,
            dtype="uint8",
            crs=ANALYSIS_CRS,
            transform=from_origin(BASE_COL * 30.0, (BASE_ROW + 2) * 30.0, 10.0, 10.0),
            nodata=255,
        ) as destination:
            destination.write(occurrence, 1)

        fraction, valid_ratio = water_comparison.aggregate_binary_water(
            raster_path, 1, water_comparison.build_occurrence_lookup(50), grid_spec, flat_indices
        )

        assert fraction.tolist() == pytest.approx([1.0, 0.0, 0.0, 1 / 9])
        assert valid_ratio.tolist() == pytest.approx([1.0, 8 / 9, 1.0, 1.0])
