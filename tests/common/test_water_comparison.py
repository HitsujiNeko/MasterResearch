"""`water_comparison` のテスト。"""

from __future__ import annotations

import pytest

from src.common import water_comparison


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
